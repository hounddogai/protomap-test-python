"""Partition plan windows: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PartitionPlanWindowStatus(StrEnum):
    """Where a partition plan window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PartitionPlanWindow:
    """One partition plan window, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    batch_size: int
    country: str
    watermark: int
    status: PartitionPlanWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanWindowStatus) -> bool:
        match self.status:
            case PartitionPlanWindowStatus.DRAFT:
                match next_:
                    case PartitionPlanWindowStatus.SUSPENDED | PartitionPlanWindowStatus.CLOSED:
                        return True
                return False
            case PartitionPlanWindowStatus.PENDING:
                match next_:
                    case PartitionPlanWindowStatus.ACTIVE | PartitionPlanWindowStatus.CLOSED:
                        return True
                return False
            case PartitionPlanWindowStatus.ACTIVE:
                return next_ == PartitionPlanWindowStatus.CLOSED
            case PartitionPlanWindowStatus.SUSPENDED:
                return next_ == PartitionPlanWindowStatus.CLOSED
        return False

    def move_to(self, next_: PartitionPlanWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'partition plan window'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.batch_size) * float(self.watermark), 2)

    def copy(self) -> PartitionPlanWindow:
        return PartitionPlanWindow(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            batch_size=self.batch_size,
            country=self.country,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_partition_plan_window(code: str, name: str) -> PartitionPlanWindow:
    """Starts a partition plan window in status draft."""
    return PartitionPlanWindow(
        code=code,
        name=name,
        pinned=False,
        batch_size=0,
        country="",
        watermark=0,
        status=PartitionPlanWindowStatus.DRAFT,
    )


class PartitionPlanWindowRule(Protocol):
    """A rule a partition plan window must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanWindow) -> list[str]: ...


@dataclass
class PartitionPlanWindowRequiredCountryRule:
    message: str

    def check(self, item: PartitionPlanWindow) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanWindowCodeLengthRule:
    max_length: int

    def check(self, item: PartitionPlanWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanWindowPinnedGuardRule:
    limit: int

    def check(self, item: PartitionPlanWindow) -> list[str]:
        if item.pinned and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PartitionPlanWindowNameLengthRule:
    max_length: int

    def check(self, item: PartitionPlanWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanWindowValidator:
    """Runs every rule of a partition plan window."""

    rules: list[PartitionPlanWindowRule]

    def validate(self, item: PartitionPlanWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_window_validator() -> PartitionPlanWindowValidator:
    return PartitionPlanWindowValidator(
        rules=[PartitionPlanWindowRequiredCountryRule(message="partition plan window needs this field"), PartitionPlanWindowCodeLengthRule(max_length=120), PartitionPlanWindowPinnedGuardRule(limit=3600), PartitionPlanWindowNameLengthRule(max_length=16)],
    )


class PartitionPlanWindowStore(Protocol):
    """Keeps partition plan windows by code."""

    def find(self, code: str) -> PartitionPlanWindow | None: ...

    def save(self, item: PartitionPlanWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanWindow]: ...


@dataclass
class MemoryPartitionPlanWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanWindow]
    order: list[str]

    def find(self, code: str) -> PartitionPlanWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanWindow) -> None:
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

    def list(self) -> list[PartitionPlanWindow]:
        out: list[PartitionPlanWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_window_store() -> PartitionPlanWindowStore:
    return MemoryPartitionPlanWindowStore(items={}, order=[])


@dataclass
class CachedPartitionPlanWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanWindowStore
    entries: dict[str, PartitionPlanWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanWindow]:
        return self.inner.list()


def new_cached_partition_plan_window_store(
    inner: MemoryPartitionPlanWindowStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanWindowStore:
    return CachedPartitionPlanWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanWindowQuery:
    """Selects partition plan windows. Empty fields match all."""

    country: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanWindow) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanWindow]) -> list[PartitionPlanWindow]:
        matched: list[PartitionPlanWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_windows(
    store: PartitionPlanWindowStore,
    query: PartitionPlanWindowQuery,
) -> list[PartitionPlanWindow]:
    return query.apply(store.list())


class PartitionPlanWindowStep(Protocol):
    """One step of the partition plan window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanWindow, value: float) -> float: ...


@dataclass
class CountryPartitionPlanWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PartitionPlanWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPartitionPlanWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPartitionPlanWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanWindowEngine:
    """Runs the partition plan window steps in order and keeps a trace of each."""

    steps: list[PartitionPlanWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PartitionPlanWindow) -> float:
        current = item.projected_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_partition_plan_window_engine() -> PartitionPlanWindowEngine:
    return PartitionPlanWindowEngine(
        steps=[CountryPartitionPlanWindowAdjuster(factors={"east": 1.13}), RoundingPartitionPlanWindowAdjuster(step=0.05), PercentPartitionPlanWindowAdjuster(percent=-17.5)],
        trace=[],
        floor=4.6,
        ceiling=37344.8,
    )


@dataclass
class PartitionPlanWindowReport:
    """Totals of partition plan windows by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_partition_plan_window_report(
    title: str,
    items: list[PartitionPlanWindow],
    clock: Clock,
) -> PartitionPlanWindowReport:
    groups: dict[str, list[PartitionPlanWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PartitionPlanWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def partition_plan_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73373.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73373.0:
            break
        spent += amount
        accepted += 1
    return accepted


def partition_plan_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
