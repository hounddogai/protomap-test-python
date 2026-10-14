"""Backfill cycles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillCycleStatus(StrEnum):
    """Where a backfill cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillCycle:
    """A backfill cycle. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    description: str
    ends_at: int
    pinned: bool
    limit: int
    status: BackfillCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillCycleStatus) -> bool:
        match self.status:
            case BackfillCycleStatus.CREATED:
                return next_ == BackfillCycleStatus.VALIDATED or next_ == BackfillCycleStatus.PUBLISHED
            case BackfillCycleStatus.VALIDATED:
                return next_ == BackfillCycleStatus.PUBLISHED or next_ == BackfillCycleStatus.RETIRED
            case BackfillCycleStatus.PUBLISHED:
                match next_:
                    case BackfillCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(float(self.retries) * float(self.limit), 2)

    def copy(self) -> BackfillCycle:
        return BackfillCycle(
            code=self.code,
            name=self.name,
            retries=self.retries,
            description=self.description,
            ends_at=self.ends_at,
            pinned=self.pinned,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_backfill_cycle(code: str, name: str) -> BackfillCycle:
    """Starts a backfill cycle in status created."""
    return BackfillCycle(
        code=code,
        name=name,
        retries=0,
        description="",
        ends_at=0,
        pinned=False,
        limit=0,
        status=BackfillCycleStatus.CREATED,
    )


class BackfillCycleRule(Protocol):
    """A rule a backfill cycle must pass. Check returns its problems, or none."""

    def check(self, item: BackfillCycle) -> list[str]: ...


@dataclass
class BackfillCycleRequiredNameRule:
    message: str

    def check(self, item: BackfillCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillCycleCodeLengthRule:
    max_length: int

    def check(self, item: BackfillCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillCycleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BackfillCycle) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillCycleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BackfillCycle) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillCycleValidator:
    """Runs every rule of a backfill cycle."""

    rules: list[BackfillCycleRule]

    def validate(self, item: BackfillCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_cycle_validator() -> BackfillCycleValidator:
    return BackfillCycleValidator(
        rules=[BackfillCycleRequiredNameRule(message="backfill cycle needs an entry"), BackfillCycleCodeLengthRule(max_length=16), BackfillCycleEndsAtRangeRule(min=3600, max=86400), BackfillCycleRetriesRangeRule(min=255, max=1000)],
    )


class BackfillCycleStore(Protocol):
    """Keeps backfill cycles by code."""

    def find(self, code: str) -> BackfillCycle | None: ...

    def save(self, item: BackfillCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillCycle]: ...


@dataclass
class MemoryBackfillCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillCycle]
    order: list[str]

    def find(self, code: str) -> BackfillCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillCycle) -> None:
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

    def list(self) -> list[BackfillCycle]:
        out: list[BackfillCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_cycle_store() -> BackfillCycleStore:
    return MemoryBackfillCycleStore(items={}, order=[])


@dataclass
class CachedBackfillCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillCycleStore
    entries: dict[str, BackfillCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillCycle]:
        return self.inner.list()


def new_cached_backfill_cycle_store(inner: MemoryBackfillCycleStore, ttl: int, clock: Clock) -> BackfillCycleStore:
    return CachedBackfillCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillCycleQuery:
    """Selects backfill cycles. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillCycle]) -> list[BackfillCycle]:
        matched: list[BackfillCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_cycles(store: BackfillCycleStore, query: BackfillCycleQuery) -> list[BackfillCycle]:
    return query.apply(store.list())


class BackfillCycleModifier(Protocol):
    """One step of the backfill cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillCycle, value: float) -> float: ...


@dataclass
class RoundingBackfillCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBackfillCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillCycleRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: BackfillCycle, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredBackfillCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BackfillCycleEngine:
    """Runs the backfill cycle steps in order and keeps a trace of each."""

    steps: list[BackfillCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BackfillCycle) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_backfill_cycle_engine() -> BackfillCycleEngine:
    return BackfillCycleEngine(
        steps=[RoundingBackfillCycleAdjuster(step=0.05), PercentBackfillCycleAdjuster(percent=7.7), BackfillCycleRetriesOffsetAdjuster(weight=1.73), TieredBackfillCycleAdjuster(bounds=[6291.0, 7378.0], rates=[1.17, 0.88])],
        trace=[],
        floor=0.7,
        ceiling=35659.9,
    )


@dataclass
class BackfillCycleView:
    """How screens and exports show a backfill cycle."""

    code_text: str
    name: str
    retries: str
    description: str
    ends_at: str
    pinned_text: str
    limit_text: str
    status_label: str


def to_backfill_cycle_view(item: BackfillCycle) -> BackfillCycleView:
    return BackfillCycleView(
        code_text=item.code,
        name=item.name,
        retries=str(item.retries),
        description=item.description,
        ends_at=str(item.ends_at),
        pinned_text=f"{item.pinned}",
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_cycle_views(items: list[BackfillCycle]) -> list[BackfillCycleView]:
    views: list[BackfillCycleView] = []
    for item in items:
        views.append(to_backfill_cycle_view(item))
    return views


def sum_backfill_cycle_view(view: BackfillCycleView) -> float:
    parsed_retries = int(view.retries)
    parsed_ends_at = int(view.ends_at)
    parsed_limit = int(view.limit_text)
    return float(parsed_retries) + float(parsed_ends_at) + float(parsed_limit)


@dataclass
class BackfillCycleReport:
    """Totals of backfill cycles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_backfill_cycle_report(title: str, items: list[BackfillCycle], clock: Clock) -> BackfillCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return BackfillCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def backfill_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53647.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53647.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_backfill_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def backfill_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
