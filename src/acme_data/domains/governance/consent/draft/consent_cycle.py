"""Consent cycles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentCycleStatus(StrEnum):
    """Where a consent cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsentCycle:
    """A consent cycle as the consent team keeps it."""

    code: str
    label: str
    visible: bool
    retries: int
    owner_id: str
    weight: float
    bytes_scanned: int
    grace_days: int
    summary: str
    amount: float
    status: ConsentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsentCycleStatus) -> bool:
        match self.status:
            case ConsentCycleStatus.PROPOSED:
                return next_ == ConsentCycleStatus.REJECTED or next_ == ConsentCycleStatus.WITHDRAWN
            case ConsentCycleStatus.APPROVED:
                match next_:
                    case ConsentCycleStatus.REJECTED | ConsentCycleStatus.WITHDRAWN:
                        return True
                return False
            case ConsentCycleStatus.REJECTED:
                return next_ == ConsentCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ConsentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.retries) - float(self.bytes_scanned), 2)

    def copy(self) -> ConsentCycle:
        return ConsentCycle(
            code=self.code,
            label=self.label,
            visible=self.visible,
            retries=self.retries,
            owner_id=self.owner_id,
            weight=self.weight,
            bytes_scanned=self.bytes_scanned,
            grace_days=self.grace_days,
            summary=self.summary,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consent_cycle(code: str, label: str) -> ConsentCycle:
    """Starts a consent cycle in status proposed."""
    return ConsentCycle(
        code=code,
        label=label,
        visible=False,
        retries=0,
        owner_id="",
        weight=0.0,
        bytes_scanned=0,
        grace_days=0,
        summary="",
        amount=0.0,
        status=ConsentCycleStatus.PROPOSED,
    )


class ConsentCycleRule(Protocol):
    """A rule a consent cycle must pass. Check returns its problems, or none."""

    def check(self, item: ConsentCycle) -> list[str]: ...


@dataclass
class ConsentCycleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ConsentCycle) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentCycleRequiredSummaryRule:
    message: str

    def check(self, item: ConsentCycle) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentCycleLabelLengthRule:
    max_length: int

    def check(self, item: ConsentCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentCycleValidator:
    """Runs every rule of a consent cycle."""

    rules: list[ConsentCycleRule]

    def validate(self, item: ConsentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_cycle_validator() -> ConsentCycleValidator:
    return ConsentCycleValidator(
        rules=[ConsentCycleBytesScannedRangeRule(min=32, max=86400), ConsentCycleRequiredSummaryRule(message="consent cycle needs an entry"), ConsentCycleLabelLengthRule(max_length=1000)],
    )


class ConsentCycleStore(Protocol):
    """Keeps consent cycles by code."""

    def find(self, code: str) -> ConsentCycle | None: ...

    def save(self, item: ConsentCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentCycle]: ...


@dataclass
class MemoryConsentCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentCycle]
    order: list[str]

    def find(self, code: str) -> ConsentCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentCycle) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ConsentCycle]:
        out: list[ConsentCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_cycle_store() -> ConsentCycleStore:
    return MemoryConsentCycleStore(items={}, order=[])


@dataclass
class CachedConsentCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentCycleStore
    entries: dict[str, ConsentCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentCycle]:
        return self.inner.list()


def new_cached_consent_cycle_store(inner: MemoryConsentCycleStore, ttl: int, clock: Clock) -> ConsentCycleStore:
    return CachedConsentCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentCycleQuery:
    """Selects consent cycles. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentCycle]) -> list[ConsentCycle]:
        matched: list[ConsentCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_cycles(store: ConsentCycleStore, query: ConsentCycleQuery) -> list[ConsentCycle]:
    return query.apply(store.list())


class ConsentCycleModifier(Protocol):
    """One step of the consent cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentCycle, value: float) -> float: ...


@dataclass
class CapConsentCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsentCycleAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: ConsentCycle, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class FlaggedConsentCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsentCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentConsentCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsentCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConsentCycleEngine:
    """Runs the consent cycle steps in order and keeps a trace of each."""

    steps: list[ConsentCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentCycle) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_cycle_engine(flags: Registry) -> ConsentCycleEngine:
    return ConsentCycleEngine(
        steps=[CapConsentCycleAdjuster(cap=14196.0), ConsentCycleAmountOffsetAdjuster(weight=0.25), FlaggedConsentCycleAdjuster(flags=flags, flag="consent-cycle-batched", percent=5.4), RoundingConsentCycleAdjuster(step=0.05), PercentConsentCycleAdjuster(percent=-13.6), MinimumConsentCycleAdjuster(minimum=14.5)],
        trace=[],
        floor=0.1,
        ceiling=11433.5,
    )


@dataclass
class ConsentCycleView:
    """How screens and exports show a consent cycle."""

    code: str
    label: str
    visible_text: str
    retries: str
    owner_id_text: str
    weight: str
    bytes_scanned: str
    grace_days_text: str
    summary: str
    amount: str
    status_label: str


def to_consent_cycle_view(item: ConsentCycle) -> ConsentCycleView:
    return ConsentCycleView(
        code=item.code,
        label=truncate(item.label, 40),
        visible_text=f"{item.visible}",
        retries=str(item.retries),
        owner_id_text=truncate(item.owner_id, 40),
        weight=format(item.weight, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        grace_days_text=str(item.grace_days),
        summary=item.summary,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consent_cycle_views(items: list[ConsentCycle]) -> list[ConsentCycleView]:
    views: list[ConsentCycleView] = []
    for item in items:
        views.append(to_consent_cycle_view(item))
    return views


def sum_consent_cycle_view(view: ConsentCycleView) -> float:
    parsed_retries = int(view.retries)
    parsed_weight = float(view.weight)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_retries) + parsed_weight + float(parsed_bytes_scanned)


@dataclass
class ConsentCycleReport:
    """Totals of consent cycles by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_consent_cycle_report(title: str, items: list[ConsentCycle], clock: Clock) -> ConsentCycleReport:
    groups: dict[str, list[ConsentCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ConsentCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consent_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76935.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76935.0:
            break
        spent += amount
        accepted += 1
    return accepted


def consent_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_consent_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
