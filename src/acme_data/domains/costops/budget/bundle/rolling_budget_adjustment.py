"""Rolling budget adjustments: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingBudgetAdjustmentStatus(StrEnum):
    """Where a rolling budget adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingBudgetAdjustment:
    """One rolling budget adjustment, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    score: float
    revision: int
    status: RollingBudgetAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBudgetAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingBudgetAdjustmentStatus) -> bool:
        match self.status:
            case RollingBudgetAdjustmentStatus.NEW:
                match next_:
                    case RollingBudgetAdjustmentStatus.RUNNING | RollingBudgetAdjustmentStatus.FAILED:
                        return True
                return False
            case RollingBudgetAdjustmentStatus.QUEUED:
                match next_:
                    case RollingBudgetAdjustmentStatus.FAILED:
                        return True
                return False
            case RollingBudgetAdjustmentStatus.RUNNING:
                return next_ == RollingBudgetAdjustmentStatus.DONE or next_ == RollingBudgetAdjustmentStatus.FAILED
            case RollingBudgetAdjustmentStatus.DONE:
                return next_ == RollingBudgetAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: RollingBudgetAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling budget adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'rolling budget adjustment'} {self.code}"

    def projected_value(self) -> float:
        return round(self.score - float(self.revision), 2)

    def copy(self) -> RollingBudgetAdjustment:
        return RollingBudgetAdjustment(
            code=self.code,
            name=self.name,
            segment=self.segment,
            score=self.score,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_budget_adjustment(code: str, name: str) -> RollingBudgetAdjustment:
    """Starts a rolling budget adjustment in status new."""
    return RollingBudgetAdjustment(
        code=code,
        name=name,
        segment="",
        score=0.0,
        revision=0,
        status=RollingBudgetAdjustmentStatus.NEW,
    )


class RollingBudgetAdjustmentRule(Protocol):
    """A rule a rolling budget adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RollingBudgetAdjustment) -> list[str]: ...


@dataclass
class RollingBudgetAdjustmentAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: RollingBudgetAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is blocked"]
        return []


@dataclass
class RollingBudgetAdjustmentRequiredSegmentRule:
    message: str

    def check(self, item: RollingBudgetAdjustment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBudgetAdjustmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: RollingBudgetAdjustment) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RollingBudgetAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: RollingBudgetAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingBudgetAdjustmentValidator:
    """Runs every rule of a rolling budget adjustment."""

    rules: list[RollingBudgetAdjustmentRule]

    def validate(self, item: RollingBudgetAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingBudgetAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingBudgetAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_budget_adjustment_validator() -> RollingBudgetAdjustmentValidator:
    return RollingBudgetAdjustmentValidator(
        rules=[RollingBudgetAdjustmentAllowedSegmentRule(allowed=["fallback"]), RollingBudgetAdjustmentRequiredSegmentRule(message="rolling budget adjustment needs this field"), RollingBudgetAdjustmentScoreRangeRule(min=5.2, max=375.7), RollingBudgetAdjustmentNameLengthRule(max_length=32)],
    )


class RollingBudgetAdjustmentStore(Protocol):
    """Keeps rolling budget adjustments by code."""

    def find(self, code: str) -> RollingBudgetAdjustment | None: ...

    def save(self, item: RollingBudgetAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingBudgetAdjustment]: ...


@dataclass
class MemoryRollingBudgetAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingBudgetAdjustment]
    order: list[str]

    def find(self, code: str) -> RollingBudgetAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingBudgetAdjustment) -> None:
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

    def list(self) -> list[RollingBudgetAdjustment]:
        out: list[RollingBudgetAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_budget_adjustment_store() -> RollingBudgetAdjustmentStore:
    return MemoryRollingBudgetAdjustmentStore(items={}, order=[])


@dataclass
class CachedRollingBudgetAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingBudgetAdjustmentStore
    entries: dict[str, RollingBudgetAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingBudgetAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingBudgetAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingBudgetAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingBudgetAdjustment]:
        return self.inner.list()


def new_cached_rolling_budget_adjustment_store(
    inner: MemoryRollingBudgetAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RollingBudgetAdjustmentStore:
    return CachedRollingBudgetAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingBudgetAdjustmentQuery:
    """Selects rolling budget adjustments. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingBudgetAdjustment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingBudgetAdjustment]) -> list[RollingBudgetAdjustment]:
        matched: list[RollingBudgetAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_budget_adjustments(
    store: RollingBudgetAdjustmentStore,
    query: RollingBudgetAdjustmentQuery,
) -> list[RollingBudgetAdjustment]:
    return query.apply(store.list())


class RollingBudgetAdjustmentStep(Protocol):
    """One step of the rolling budget adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingBudgetAdjustment, value: float) -> float: ...


@dataclass
class RoundingRollingBudgetAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingBudgetAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingBudgetAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingBudgetAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingBudgetAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingBudgetAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingBudgetAdjustmentEngine:
    """Runs the rolling budget adjustment steps in order and keeps a trace of each."""

    steps: list[RollingBudgetAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingBudgetAdjustment) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingBudgetAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_budget_adjustment_engine() -> RollingBudgetAdjustmentEngine:
    return RollingBudgetAdjustmentEngine(
        steps=[RoundingRollingBudgetAdjustmentAdjuster(step=1.0), PercentRollingBudgetAdjustmentAdjuster(percent=2.5), MinimumRollingBudgetAdjustmentAdjuster(minimum=41.2)],
        trace=[],
        floor=0.1,
        ceiling=74880.9,
    )


@dataclass
class RollingBudgetAdjustmentReport:
    """Totals of rolling budget adjustments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_rolling_budget_adjustment_report(
    title: str,
    items: list[RollingBudgetAdjustment],
    clock: Clock,
) -> RollingBudgetAdjustmentReport:
    groups: dict[str, list[RollingBudgetAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingBudgetAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return RollingBudgetAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_budget_adjustment(score: float) -> str:
    """Names the band a rolling budget adjustment score falls in."""
    if score < 16.1:
        return "minimal"
    if score < 28.1:
        return "medium"
    if score < 72.6:
        return "elevated"
    return "watch"


def rolling_budget_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_rolling_budget_adjustment_code(code: str) -> str:
    """Puts a rolling budget adjustment code in its canonical RBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RBA-"):
        return clean
    return f"RBA-{clean.replace(' ', '-')}"


def rolling_budget_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33815.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33815.0:
            break
        spent += amount
        accepted += 1
    return accepted
