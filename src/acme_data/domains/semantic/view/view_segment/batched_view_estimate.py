"""Batched view estimates: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class BatchedViewEstimateStatus(StrEnum):
    """Where a batched view estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedViewEstimate:
    """One batched view estimate, with what the planners need to act on it."""

    code: str
    name: str
    reviewer: str
    feature_name: str
    row_count: int
    attributes: dict[str, str]
    checksum: str
    limit: int
    owner_id: str
    priority: int
    cost: float
    status: BatchedViewEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedViewEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedViewEstimateStatus) -> bool:
        match self.status:
            case BatchedViewEstimateStatus.PROPOSED:
                match next_:
                    case BatchedViewEstimateStatus.APPROVED:
                        return True
                return False
            case BatchedViewEstimateStatus.APPROVED:
                return next_ == BatchedViewEstimateStatus.REJECTED or next_ == BatchedViewEstimateStatus.WITHDRAWN
            case BatchedViewEstimateStatus.REJECTED:
                return next_ == BatchedViewEstimateStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedViewEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched view estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched view estimate'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.row_count) * self.cost, 2)

    def copy(self) -> BatchedViewEstimate:
        return BatchedViewEstimate(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            feature_name=self.feature_name,
            row_count=self.row_count,
            attributes=self.attributes,
            checksum=self.checksum,
            limit=self.limit,
            owner_id=self.owner_id,
            priority=self.priority,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_view_estimate(code: str, name: str) -> BatchedViewEstimate:
    """Starts a batched view estimate in status proposed."""
    return BatchedViewEstimate(
        code=code,
        name=name,
        reviewer="",
        feature_name="",
        row_count=0,
        attributes={},
        checksum="",
        limit=0,
        owner_id="",
        priority=0,
        cost=0.0,
        status=BatchedViewEstimateStatus.PROPOSED,
    )


class BatchedViewEstimateRule(Protocol):
    """A rule a batched view estimate must pass. Check returns its problems, or none."""

    def check(self, item: BatchedViewEstimate) -> list[str]: ...


@dataclass
class BatchedViewEstimateRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BatchedViewEstimate) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class BatchedViewEstimateRequiredReviewerRule:
    message: str

    def check(self, item: BatchedViewEstimate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewEstimateReviewerLengthRule:
    max_length: int

    def check(self, item: BatchedViewEstimate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedViewEstimateValidator:
    """Runs every rule of a batched view estimate."""

    rules: list[BatchedViewEstimateRule]

    def validate(self, item: BatchedViewEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedViewEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedViewEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_view_estimate_validator() -> BatchedViewEstimateValidator:
    return BatchedViewEstimateValidator(
        rules=[BatchedViewEstimateRowCountRangeRule(min=32, max=3600), BatchedViewEstimateRequiredReviewerRule(message="batched view estimate needs a value"), BatchedViewEstimateReviewerLengthRule(max_length=86400)],
    )


class BatchedViewEstimateStore(Protocol):
    """Keeps batched view estimates by code."""

    def find(self, code: str) -> BatchedViewEstimate | None: ...

    def save(self, item: BatchedViewEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedViewEstimate]: ...


@dataclass
class MemoryBatchedViewEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedViewEstimate]
    order: list[str]

    def find(self, code: str) -> BatchedViewEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedViewEstimate) -> None:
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

    def list(self) -> list[BatchedViewEstimate]:
        out: list[BatchedViewEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_view_estimate_store() -> BatchedViewEstimateStore:
    return MemoryBatchedViewEstimateStore(items={}, order=[])


@dataclass
class CachedBatchedViewEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedViewEstimateStore
    entries: dict[str, BatchedViewEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedViewEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedViewEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedViewEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedViewEstimate]:
        return self.inner.list()


def new_cached_batched_view_estimate_store(
    inner: MemoryBatchedViewEstimateStore,
    ttl: int,
    clock: Clock,
) -> BatchedViewEstimateStore:
    return CachedBatchedViewEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedViewEstimateQuery:
    """Selects batched view estimates. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedViewEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedViewEstimate]) -> list[BatchedViewEstimate]:
        matched: list[BatchedViewEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_view_estimates(
    store: BatchedViewEstimateStore,
    query: BatchedViewEstimateQuery,
) -> list[BatchedViewEstimate]:
    return query.apply(store.list())


class BatchedViewEstimateAdjuster(Protocol):
    """One step of the batched view estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedViewEstimate, value: float) -> float: ...


@dataclass
class MinimumBatchedViewEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedViewEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedViewEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedViewEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedViewEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedViewEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedViewEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedViewEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBatchedViewEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedViewEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedViewEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedViewEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedViewEstimateEngine:
    """Runs the batched view estimate steps in order and keeps a trace of each."""

    steps: list[BatchedViewEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedViewEstimate) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedViewEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_view_estimate_engine(flags: Registry) -> BatchedViewEstimateEngine:
    return BatchedViewEstimateEngine(
        steps=[MinimumBatchedViewEstimateAdjuster(minimum=19.4), TieredBatchedViewEstimateAdjuster(bounds=[5637.0, 9689.0], rates=[1.16, 1.1]), CapBatchedViewEstimateAdjuster(cap=28176.0), FlaggedBatchedViewEstimateAdjuster(flags=flags, flag="batched-view-estimate-capped", percent=7.6), NameBatchedViewEstimateAdjuster(factors={"central": 1.06, "online": 1.16, "west": 0.82}), PercentBatchedViewEstimateAdjuster(percent=9.7)],
        trace=[],
        floor=0.7,
        ceiling=28778.9,
    )


def normalize_batched_view_estimate_code(code: str) -> str:
    """Puts a batched view estimate code in its canonical BVE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BVE-"):
        return clean
    return f"BVE-{clean.replace(' ', '-')}"


def classify_batched_view_estimate(score: float) -> str:
    """Names the band a batched view estimate score falls in."""
    if score < 44.5:
        return "watch"
    if score < 61.0:
        return "low"
    return "critical"
