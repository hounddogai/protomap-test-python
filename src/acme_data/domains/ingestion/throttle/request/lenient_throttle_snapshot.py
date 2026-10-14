"""Lenient throttle snapshots: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientThrottleSnapshotStatus(StrEnum):
    """Where a lenient throttle snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientThrottleSnapshot:
    """A lenient throttle snapshot as the throttle team keeps it."""

    code: str
    label: str
    reviewer: str
    ratio: float
    summary: str
    status: LenientThrottleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientThrottleSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientThrottleSnapshotStatus) -> bool:
        match self.status:
            case LenientThrottleSnapshotStatus.DRAFT:
                match next_:
                    case LenientThrottleSnapshotStatus.PENDING:
                        return True
                return False
            case LenientThrottleSnapshotStatus.PENDING:
                return next_ == LenientThrottleSnapshotStatus.SUSPENDED
            case LenientThrottleSnapshotStatus.ACTIVE:
                return next_ == LenientThrottleSnapshotStatus.SUSPENDED or next_ == LenientThrottleSnapshotStatus.CLOSED
            case LenientThrottleSnapshotStatus.SUSPENDED:
                return next_ == LenientThrottleSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: LenientThrottleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient throttle snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> LenientThrottleSnapshot:
        return LenientThrottleSnapshot(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            ratio=self.ratio,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_throttle_snapshot(code: str, label: str) -> LenientThrottleSnapshot:
    """Starts a lenient throttle snapshot in status draft."""
    return LenientThrottleSnapshot(
        code=code,
        label=label,
        reviewer="",
        ratio=0.0,
        summary="",
        status=LenientThrottleSnapshotStatus.DRAFT,
    )


class LenientThrottleSnapshotRule(Protocol):
    """A rule a lenient throttle snapshot must pass. Check returns its problems, or none."""

    def check(self, item: LenientThrottleSnapshot) -> list[str]: ...


@dataclass
class LenientThrottleSnapshotAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: LenientThrottleSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is unknown"]
        return []


@dataclass
class LenientThrottleSnapshotRequiredLabelRule:
    message: str

    def check(self, item: LenientThrottleSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientThrottleSnapshotReviewerLengthRule:
    max_length: int

    def check(self, item: LenientThrottleSnapshot) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientThrottleSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: LenientThrottleSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientThrottleSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: LenientThrottleSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientThrottleSnapshotSummaryLengthRule:
    max_length: int

    def check(self, item: LenientThrottleSnapshot) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientThrottleSnapshotValidator:
    """Runs every rule of a lenient throttle snapshot."""

    rules: list[LenientThrottleSnapshotRule]

    def validate(self, item: LenientThrottleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientThrottleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientThrottleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_throttle_snapshot_validator() -> LenientThrottleSnapshotValidator:
    return LenientThrottleSnapshotValidator(
        rules=[LenientThrottleSnapshotAllowedReviewerRule(allowed=["seasonal", "adaptive", "weighted"]), LenientThrottleSnapshotRequiredLabelRule(message="lenient throttle snapshot needs this field"), LenientThrottleSnapshotReviewerLengthRule(max_length=1000), LenientThrottleSnapshotLabelLengthRule(max_length=86400), LenientThrottleSnapshotCodeLengthRule(max_length=86400), LenientThrottleSnapshotSummaryLengthRule(max_length=3600)],
    )


class LenientThrottleSnapshotStore(Protocol):
    """Keeps lenient throttle snapshots by code."""

    def find(self, code: str) -> LenientThrottleSnapshot | None: ...

    def save(self, item: LenientThrottleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientThrottleSnapshot]: ...


@dataclass
class MemoryLenientThrottleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientThrottleSnapshot]
    order: list[str]

    def find(self, code: str) -> LenientThrottleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientThrottleSnapshot) -> None:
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

    def list(self) -> list[LenientThrottleSnapshot]:
        out: list[LenientThrottleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_throttle_snapshot_store() -> LenientThrottleSnapshotStore:
    return MemoryLenientThrottleSnapshotStore(items={}, order=[])


@dataclass
class CachedLenientThrottleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientThrottleSnapshotStore
    entries: dict[str, LenientThrottleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientThrottleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientThrottleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientThrottleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientThrottleSnapshot]:
        return self.inner.list()


def new_cached_lenient_throttle_snapshot_store(
    inner: MemoryLenientThrottleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LenientThrottleSnapshotStore:
    return CachedLenientThrottleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientThrottleSnapshotQuery:
    """Selects lenient throttle snapshots. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientThrottleSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientThrottleSnapshot]) -> list[LenientThrottleSnapshot]:
        matched: list[LenientThrottleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_throttle_snapshots(
    store: LenientThrottleSnapshotStore,
    query: LenientThrottleSnapshotQuery,
) -> list[LenientThrottleSnapshot]:
    return query.apply(store.list())


class LenientThrottleSnapshotStep(Protocol):
    """One step of the lenient throttle snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientThrottleSnapshot, value: float) -> float: ...


@dataclass
class CapLenientThrottleSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientThrottleSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientThrottleSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientThrottleSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientThrottleSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientThrottleSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelLenientThrottleSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientThrottleSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientThrottleSnapshotRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: LenientThrottleSnapshot, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class MinimumLenientThrottleSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientThrottleSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientThrottleSnapshotEngine:
    """Runs the lenient throttle snapshot steps in order and keeps a trace of each."""

    steps: list[LenientThrottleSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientThrottleSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientThrottleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_throttle_snapshot_engine(flags: Registry) -> LenientThrottleSnapshotEngine:
    return LenientThrottleSnapshotEngine(
        steps=[CapLenientThrottleSnapshotAdjuster(cap=6563.0), FlaggedLenientThrottleSnapshotAdjuster(flags=flags, flag="lenient-throttle-snapshot-default", percent=6.5), TieredLenientThrottleSnapshotAdjuster(bounds=[974.0, 2726.0, 5315.0, 7518.0], rates=[0.93, 0.88, 0.81, 0.94]), LabelLenientThrottleSnapshotAdjuster(factors={"retail": 0.95}), LenientThrottleSnapshotRatioOffsetAdjuster(weight=1.38), MinimumLenientThrottleSnapshotAdjuster(minimum=31.7)],
        trace=[],
        floor=3.1,
        ceiling=48390.1,
    )


def lenient_throttle_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_throttle_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def lenient_throttle_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73760.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73760.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_throttle_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-throttle-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
