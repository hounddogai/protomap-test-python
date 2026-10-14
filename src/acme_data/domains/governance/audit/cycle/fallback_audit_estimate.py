"""Fallback audit estimates: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackAuditEstimateStatus(StrEnum):
    """Where a fallback audit estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackAuditEstimate:
    """A fallback audit estimate. Its code is unique within a tenant."""

    code: str
    title: str
    row_count: int
    cost: float
    minimum: float
    drift: float
    name: str
    status: FallbackAuditEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAuditEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackAuditEstimateStatus) -> bool:
        match self.status:
            case FallbackAuditEstimateStatus.OPEN:
                return next_ == FallbackAuditEstimateStatus.IN_REVIEW
            case FallbackAuditEstimateStatus.IN_REVIEW:
                match next_:
                    case FallbackAuditEstimateStatus.REOPENED:
                        return True
                return False
            case FallbackAuditEstimateStatus.RESOLVED:
                match next_:
                    case FallbackAuditEstimateStatus.REOPENED | FallbackAuditEstimateStatus.ARCHIVED:
                        return True
                return False
            case FallbackAuditEstimateStatus.REOPENED:
                match next_:
                    case FallbackAuditEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackAuditEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback audit estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback audit estimate'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.cost + float(self.row_count), 2)

    def copy(self) -> FallbackAuditEstimate:
        return FallbackAuditEstimate(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            cost=self.cost,
            minimum=self.minimum,
            drift=self.drift,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_audit_estimate(code: str, title: str) -> FallbackAuditEstimate:
    """Starts a fallback audit estimate in status open."""
    return FallbackAuditEstimate(
        code=code,
        title=title,
        row_count=0,
        cost=0.0,
        minimum=0.0,
        drift=0.0,
        name="",
        status=FallbackAuditEstimateStatus.OPEN,
    )


class FallbackAuditEstimateRule(Protocol):
    """A rule a fallback audit estimate must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAuditEstimate) -> list[str]: ...


@dataclass
class FallbackAuditEstimateRequiredCodeRule:
    message: str

    def check(self, item: FallbackAuditEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAuditEstimateDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAuditEstimate) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAuditEstimateRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAuditEstimate) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAuditEstimateCostRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAuditEstimate) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAuditEstimateTitleLengthRule:
    max_length: int

    def check(self, item: FallbackAuditEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAuditEstimateRequiredTitleRule:
    message: str

    def check(self, item: FallbackAuditEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAuditEstimateValidator:
    """Runs every rule of a fallback audit estimate."""

    rules: list[FallbackAuditEstimateRule]

    def validate(self, item: FallbackAuditEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAuditEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAuditEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_audit_estimate_validator() -> FallbackAuditEstimateValidator:
    return FallbackAuditEstimateValidator(
        rules=[FallbackAuditEstimateRequiredCodeRule(message="fallback audit estimate needs this field"), FallbackAuditEstimateDriftRangeRule(min=5.8, max=3255.0), FallbackAuditEstimateRowCountRangeRule(min=16, max=86400), FallbackAuditEstimateCostRangeRule(min=8.9, max=227.7), FallbackAuditEstimateTitleLengthRule(max_length=120), FallbackAuditEstimateRequiredTitleRule(message="fallback audit estimate needs this field")],
    )


class FallbackAuditEstimateStore(Protocol):
    """Keeps fallback audit estimates by code."""

    def find(self, code: str) -> FallbackAuditEstimate | None: ...

    def save(self, item: FallbackAuditEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAuditEstimate]: ...


@dataclass
class MemoryFallbackAuditEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAuditEstimate]
    order: list[str]

    def find(self, code: str) -> FallbackAuditEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAuditEstimate) -> None:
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

    def list(self) -> list[FallbackAuditEstimate]:
        out: list[FallbackAuditEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_audit_estimate_store() -> FallbackAuditEstimateStore:
    return MemoryFallbackAuditEstimateStore(items={}, order=[])


@dataclass
class CachedFallbackAuditEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAuditEstimateStore
    entries: dict[str, FallbackAuditEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAuditEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAuditEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAuditEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAuditEstimate]:
        return self.inner.list()


def new_cached_fallback_audit_estimate_store(
    inner: MemoryFallbackAuditEstimateStore,
    ttl: int,
    clock: Clock,
) -> FallbackAuditEstimateStore:
    return CachedFallbackAuditEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAuditEstimateQuery:
    """Selects fallback audit estimates. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAuditEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAuditEstimate]) -> list[FallbackAuditEstimate]:
        matched: list[FallbackAuditEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_audit_estimates(
    store: FallbackAuditEstimateStore,
    query: FallbackAuditEstimateQuery,
) -> list[FallbackAuditEstimate]:
    return query.apply(store.list())


class FallbackAuditEstimateAdjuster(Protocol):
    """One step of the fallback audit estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackAuditEstimate, value: float) -> float: ...


@dataclass
class CapFallbackAuditEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackAuditEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredFallbackAuditEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackAuditEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackAuditEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackAuditEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackAuditEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackAuditEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackAuditEstimateMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: FallbackAuditEstimate, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class PercentFallbackAuditEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackAuditEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackAuditEstimateEngine:
    """Runs the fallback audit estimate steps in order and keeps a trace of each."""

    steps: list[FallbackAuditEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackAuditEstimate) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackAuditEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_audit_estimate_engine() -> FallbackAuditEstimateEngine:
    return FallbackAuditEstimateEngine(
        steps=[CapFallbackAuditEstimateAdjuster(cap=35286.0), TieredFallbackAuditEstimateAdjuster(bounds=[4203.0, 5017.0, 8760.0], rates=[1.12, 1.04, 1.19]), RoundingFallbackAuditEstimateAdjuster(step=1.0), MinimumFallbackAuditEstimateAdjuster(minimum=44.2), FallbackAuditEstimateMinimumOffsetAdjuster(weight=1.32), PercentFallbackAuditEstimateAdjuster(percent=2.2)],
        trace=[],
        floor=2.5,
        ceiling=29886.0,
    )


def classify_fallback_audit_estimate(score: float) -> str:
    """Names the band a fallback audit estimate score falls in."""
    if score < 22.4:
        return "watch"
    if score < 56.5:
        return "medium"
    return "low"


def fallback_audit_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
