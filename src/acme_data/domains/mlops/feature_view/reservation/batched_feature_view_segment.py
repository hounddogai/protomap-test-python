"""Batched feature view segments: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.schedule.deployment_schedule import classify_deployment_schedule
from acme_data.domains.mlops.deployment.schedule.weighted_deployment_entry import WeightedDeploymentEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class BatchedFeatureViewSegmentStatus(StrEnum):
    """Where a batched feature view segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedFeatureViewSegment:
    """A batched feature view segment as the feature view team keeps it."""

    code: str
    label: str
    grace_days: int
    notes: str
    phone: str
    attributes: dict[str, str]
    currency: str
    cost: float
    window_days: int
    bytes_scanned: int
    status: BatchedFeatureViewSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedFeatureViewSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedFeatureViewSegmentStatus) -> bool:
        match self.status:
            case BatchedFeatureViewSegmentStatus.DRAFT:
                return next_ == BatchedFeatureViewSegmentStatus.ACTIVE or next_ == BatchedFeatureViewSegmentStatus.SUSPENDED
            case BatchedFeatureViewSegmentStatus.PENDING:
                match next_:
                    case BatchedFeatureViewSegmentStatus.SUSPENDED:
                        return True
                return False
            case BatchedFeatureViewSegmentStatus.ACTIVE:
                match next_:
                    case BatchedFeatureViewSegmentStatus.SUSPENDED | BatchedFeatureViewSegmentStatus.CLOSED:
                        return True
                return False
            case BatchedFeatureViewSegmentStatus.SUSPENDED:
                match next_:
                    case BatchedFeatureViewSegmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedFeatureViewSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched feature view segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(float(self.grace_days) + self.cost, 2)

    def copy(self) -> BatchedFeatureViewSegment:
        return BatchedFeatureViewSegment(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            notes=self.notes,
            phone=self.phone,
            attributes=self.attributes,
            currency=self.currency,
            cost=self.cost,
            window_days=self.window_days,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_feature_view_segment(code: str, label: str) -> BatchedFeatureViewSegment:
    """Starts a batched feature view segment in status draft."""
    return BatchedFeatureViewSegment(
        code=code,
        label=label,
        grace_days=0,
        notes="",
        phone="",
        attributes={},
        currency="",
        cost=0.0,
        window_days=0,
        bytes_scanned=0,
        status=BatchedFeatureViewSegmentStatus.DRAFT,
    )


class BatchedFeatureViewSegmentRule(Protocol):
    """A rule a batched feature view segment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedFeatureViewSegment) -> list[str]: ...


@dataclass
class BatchedFeatureViewSegmentAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: BatchedFeatureViewSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is inconsistent"]
        return []


@dataclass
class BatchedFeatureViewSegmentLabelLengthRule:
    max_length: int

    def check(self, item: BatchedFeatureViewSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedFeatureViewSegmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: BatchedFeatureViewSegment) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class BatchedFeatureViewSegmentWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: BatchedFeatureViewSegment) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedFeatureViewSegmentPhoneLengthRule:
    max_length: int

    def check(self, item: BatchedFeatureViewSegment) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedFeatureViewSegmentRequiredCodeRule:
    message: str

    def check(self, item: BatchedFeatureViewSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedFeatureViewSegmentValidator:
    """Runs every rule of a batched feature view segment."""

    rules: list[BatchedFeatureViewSegmentRule]

    def validate(self, item: BatchedFeatureViewSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedFeatureViewSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedFeatureViewSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_feature_view_segment_validator() -> BatchedFeatureViewSegmentValidator:
    return BatchedFeatureViewSegmentValidator(
        rules=[BatchedFeatureViewSegmentAllowedCurrencyRule(allowed=["seasonal"]), BatchedFeatureViewSegmentLabelLengthRule(max_length=255), BatchedFeatureViewSegmentBytesScannedRangeRule(min=16, max=86400), BatchedFeatureViewSegmentWindowDaysRangeRule(min=32, max=86400), BatchedFeatureViewSegmentPhoneLengthRule(max_length=32), BatchedFeatureViewSegmentRequiredCodeRule(message="batched feature view segment needs this field")],
    )


class BatchedFeatureViewSegmentStore(Protocol):
    """Keeps batched feature view segments by code."""

    def find(self, code: str) -> BatchedFeatureViewSegment | None: ...

    def save(self, item: BatchedFeatureViewSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedFeatureViewSegment]: ...


@dataclass
class MemoryBatchedFeatureViewSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedFeatureViewSegment]
    order: list[str]

    def find(self, code: str) -> BatchedFeatureViewSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedFeatureViewSegment) -> None:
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

    def list(self) -> list[BatchedFeatureViewSegment]:
        out: list[BatchedFeatureViewSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_feature_view_segment_store() -> BatchedFeatureViewSegmentStore:
    return MemoryBatchedFeatureViewSegmentStore(items={}, order=[])


@dataclass
class CachedBatchedFeatureViewSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedFeatureViewSegmentStore
    entries: dict[str, BatchedFeatureViewSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedFeatureViewSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedFeatureViewSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedFeatureViewSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedFeatureViewSegment]:
        return self.inner.list()


def new_cached_batched_feature_view_segment_store(
    inner: MemoryBatchedFeatureViewSegmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedFeatureViewSegmentStore:
    return CachedBatchedFeatureViewSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedFeatureViewSegmentQuery:
    """Selects batched feature view segments. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedFeatureViewSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedFeatureViewSegment]) -> list[BatchedFeatureViewSegment]:
        matched: list[BatchedFeatureViewSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_feature_view_segments(
    store: BatchedFeatureViewSegmentStore,
    query: BatchedFeatureViewSegmentQuery,
) -> list[BatchedFeatureViewSegment]:
    return query.apply(store.list())


class BatchedFeatureViewSegmentModifier(Protocol):
    """One step of the batched feature view segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedFeatureViewSegment, value: float) -> float: ...


@dataclass
class FlaggedBatchedFeatureViewSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedFeatureViewSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedFeatureViewSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedFeatureViewSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelBatchedFeatureViewSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedFeatureViewSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedFeatureViewSegmentEngine:
    """Runs the batched feature view segment steps in order and keeps a trace of each."""

    steps: list[BatchedFeatureViewSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedFeatureViewSegment) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedFeatureViewSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_feature_view_segment_engine(flags: Registry) -> BatchedFeatureViewSegmentEngine:
    return BatchedFeatureViewSegmentEngine(
        steps=[FlaggedBatchedFeatureViewSegmentAdjuster(flags=flags, flag="batched-feature-view-segment-capped", percent=4.9), CapBatchedFeatureViewSegmentAdjuster(cap=30864.0), LabelBatchedFeatureViewSegmentAdjuster(factors={"online": 1.1, "east": 0.7, "central": 0.92})],
        trace=[],
        floor=2.4,
        ceiling=95843.9,
    )


def batched_feature_view_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_batched_feature_view_segment_code(code: str) -> str:
    """Puts a batched feature view segment code in its canonical BFVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BFVS-"):
        return clean
    return f"BFVS-{clean.replace(' ', '-')}"


def batched_feature_view_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_deployment_entries_for_segment(items: list[WeightedDeploymentEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_batched_feature_view_segments_from_entry(
    items: list[WeightedDeploymentEntry],
) -> list[BatchedFeatureViewSegment]:
    out: list[BatchedFeatureViewSegment] = []
    for item in items:
        derived = new_batched_feature_view_segment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_batched_feature_view_segment(item: BatchedFeatureViewSegment) -> str:
    return classify_deployment_schedule(item.effective_load())
