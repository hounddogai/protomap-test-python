"""Strict domain variances: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictDomainVarianceStatus(StrEnum):
    """Where a strict domain variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictDomainVariance:
    """The record of a strict domain variance and its current status."""

    code: str
    label: str
    window_days: int
    priority: int
    job_id: str
    status: StrictDomainVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDomainVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictDomainVarianceStatus) -> bool:
        match self.status:
            case StrictDomainVarianceStatus.REQUESTED:
                match next_:
                    case StrictDomainVarianceStatus.GRANTED | StrictDomainVarianceStatus.EXPIRED:
                        return True
                return False
            case StrictDomainVarianceStatus.GRANTED:
                match next_:
                    case StrictDomainVarianceStatus.REVOKED:
                        return True
                return False
            case StrictDomainVarianceStatus.REVOKED:
                match next_:
                    case StrictDomainVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictDomainVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict domain variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict domain variance'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.priority) - float(self.window_days), 2)

    def copy(self) -> StrictDomainVariance:
        return StrictDomainVariance(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            priority=self.priority,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_domain_variance(code: str, label: str) -> StrictDomainVariance:
    """Starts a strict domain variance in status requested."""
    return StrictDomainVariance(
        code=code,
        label=label,
        window_days=0,
        priority=0,
        job_id="",
        status=StrictDomainVarianceStatus.REQUESTED,
    )


class StrictDomainVarianceRule(Protocol):
    """A rule a strict domain variance must pass. Check returns its problems, or none."""

    def check(self, item: StrictDomainVariance) -> list[str]: ...


@dataclass
class StrictDomainVarianceCodeLengthRule:
    max_length: int

    def check(self, item: StrictDomainVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDomainVarianceCodePrefixRule:
    prefix: str

    def check(self, item: StrictDomainVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDomainVarianceJobIdLengthRule:
    max_length: int

    def check(self, item: StrictDomainVariance) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDomainVarianceLabelLengthRule:
    max_length: int

    def check(self, item: StrictDomainVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDomainVarianceValidator:
    """Runs every rule of a strict domain variance."""

    rules: list[StrictDomainVarianceRule]

    def validate(self, item: StrictDomainVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictDomainVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDomainVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_domain_variance_validator() -> StrictDomainVarianceValidator:
    return StrictDomainVarianceValidator(
        rules=[StrictDomainVarianceCodeLengthRule(max_length=120), StrictDomainVarianceCodePrefixRule(prefix="REF"), StrictDomainVarianceJobIdLengthRule(max_length=80), StrictDomainVarianceLabelLengthRule(max_length=32)],
    )


class StrictDomainVarianceStore(Protocol):
    """Keeps strict domain variances by code."""

    def find(self, code: str) -> StrictDomainVariance | None: ...

    def save(self, item: StrictDomainVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDomainVariance]: ...


@dataclass
class MemoryStrictDomainVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDomainVariance]
    order: list[str]

    def find(self, code: str) -> StrictDomainVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDomainVariance) -> None:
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

    def list(self) -> list[StrictDomainVariance]:
        out: list[StrictDomainVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_domain_variance_store() -> StrictDomainVarianceStore:
    return MemoryStrictDomainVarianceStore(items={}, order=[])


@dataclass
class CachedStrictDomainVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDomainVarianceStore
    entries: dict[str, StrictDomainVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDomainVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDomainVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDomainVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDomainVariance]:
        return self.inner.list()


def new_cached_strict_domain_variance_store(
    inner: MemoryStrictDomainVarianceStore,
    ttl: int,
    clock: Clock,
) -> StrictDomainVarianceStore:
    return CachedStrictDomainVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDomainVarianceQuery:
    """Selects strict domain variances. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDomainVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDomainVariance]) -> list[StrictDomainVariance]:
        matched: list[StrictDomainVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_domain_variances(
    store: StrictDomainVarianceStore,
    query: StrictDomainVarianceQuery,
) -> list[StrictDomainVariance]:
    return query.apply(store.list())


class StrictDomainVarianceModifier(Protocol):
    """One step of the strict domain variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDomainVariance, value: float) -> float: ...


@dataclass
class StrictDomainVariancePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: StrictDomainVariance, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedStrictDomainVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictDomainVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictDomainVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictDomainVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictDomainVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictDomainVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictDomainVarianceEngine:
    """Runs the strict domain variance steps in order and keeps a trace of each."""

    steps: list[StrictDomainVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictDomainVariance) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictDomainVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_domain_variance_engine(flags: Registry) -> StrictDomainVarianceEngine:
    return StrictDomainVarianceEngine(
        steps=[StrictDomainVariancePriorityOffsetAdjuster(weight=0.25), FlaggedStrictDomainVarianceAdjuster(flags=flags, flag="strict-domain-variance-legacy", percent=-2.8), TieredStrictDomainVarianceAdjuster(bounds=[292.0, 8102.0], rates=[0.83, 1.15]), MinimumStrictDomainVarianceAdjuster(minimum=0.3)],
        trace=[],
        floor=4.9,
        ceiling=13951.5,
    )


@dataclass
class StrictDomainVarianceView:
    """How screens and exports show a strict domain variance."""

    code: str
    label: str
    window_days: str
    priority_text: str
    job_id_text: str
    status_label: str


def to_strict_domain_variance_view(item: StrictDomainVariance) -> StrictDomainVarianceView:
    return StrictDomainVarianceView(
        code=truncate(item.code, 40),
        label=item.label,
        window_days=str(item.window_days),
        priority_text=str(item.priority),
        job_id_text=truncate(item.job_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_strict_domain_variance_views(items: list[StrictDomainVariance]) -> list[StrictDomainVarianceView]:
    views: list[StrictDomainVarianceView] = []
    for item in items:
        views.append(to_strict_domain_variance_view(item))
    return views


def sum_strict_domain_variance_view(view: StrictDomainVarianceView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_priority = int(view.priority_text)
    return float(parsed_window_days) + float(parsed_priority)


@dataclass
class StrictDomainVarianceReport:
    """Totals of strict domain variances by label."""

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


def build_strict_domain_variance_report(
    title: str,
    items: list[StrictDomainVariance],
    clock: Clock,
) -> StrictDomainVarianceReport:
    groups: dict[str, list[StrictDomainVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictDomainVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return StrictDomainVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictDomainVarianceDesk:
    """Moves strict domain variances through their life cycle and keeps a journal of what it did."""

    store: StrictDomainVarianceStore
    validator: StrictDomainVarianceValidator
    clock: Clock
    journal: list[str]
    engine: StrictDomainVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictDomainVarianceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictDomainVarianceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain variance {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_domain_variance_desk(
    store: StrictDomainVarianceStore,
    clock: Clock,
    flags: Registry,
) -> StrictDomainVarianceDesk:
    return StrictDomainVarianceDesk(
        store=store,
        validator=default_strict_domain_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_domain_variance_engine(flags),
    )


def strict_domain_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59975.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59975.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_strict_domain_variance_code(code: str) -> str:
    """Puts a strict domain variance code in its canonical SDV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDV-"):
        return clean
    return f"SDV-{clean.replace(' ', '-')}"
