"""Feature view adjustments: the record, its validation rules, stores, calculation, and policies."""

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


class FeatureViewAdjustmentStatus(StrEnum):
    """Where a feature view adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FeatureViewAdjustment:
    """A feature view adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    row_count: int
    ceiling: float
    dataset_id: str
    sequence: int
    status: FeatureViewAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewAdjustmentStatus) -> bool:
        match self.status:
            case FeatureViewAdjustmentStatus.DRAFT:
                match next_:
                    case FeatureViewAdjustmentStatus.ACTIVE:
                        return True
                return False
            case FeatureViewAdjustmentStatus.PENDING:
                match next_:
                    case FeatureViewAdjustmentStatus.ACTIVE | FeatureViewAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case FeatureViewAdjustmentStatus.ACTIVE:
                return next_ == FeatureViewAdjustmentStatus.SUSPENDED or next_ == FeatureViewAdjustmentStatus.CLOSED
            case FeatureViewAdjustmentStatus.SUSPENDED:
                return next_ == FeatureViewAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: FeatureViewAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.ceiling * float(self.row_count), 2)

    def copy(self) -> FeatureViewAdjustment:
        return FeatureViewAdjustment(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            ceiling=self.ceiling,
            dataset_id=self.dataset_id,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_adjustment(code: str, name: str) -> FeatureViewAdjustment:
    """Starts a feature view adjustment in status draft."""
    return FeatureViewAdjustment(
        code=code,
        name=name,
        row_count=0,
        ceiling=0.0,
        dataset_id="",
        sequence=0,
        status=FeatureViewAdjustmentStatus.DRAFT,
    )


class FeatureViewAdjustmentRule(Protocol):
    """A rule a feature view adjustment must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewAdjustment) -> list[str]: ...


@dataclass
class FeatureViewAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewAdjustmentRequiredDatasetIdRule:
    message: str

    def check(self, item: FeatureViewAdjustment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewAdjustmentRequiredNameRule:
    message: str

    def check(self, item: FeatureViewAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: FeatureViewAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewAdjustmentValidator:
    """Runs every rule of a feature view adjustment."""

    rules: list[FeatureViewAdjustmentRule]

    def validate(self, item: FeatureViewAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_adjustment_validator() -> FeatureViewAdjustmentValidator:
    return FeatureViewAdjustmentValidator(
        rules=[FeatureViewAdjustmentCodePrefixRule(prefix="Q"), FeatureViewAdjustmentRequiredDatasetIdRule(message="feature view adjustment needs this field"), FeatureViewAdjustmentRequiredNameRule(message="feature view adjustment needs this field"), FeatureViewAdjustmentNameLengthRule(max_length=80)],
    )


class FeatureViewAdjustmentStore(Protocol):
    """Keeps feature view adjustments by code."""

    def find(self, code: str) -> FeatureViewAdjustment | None: ...

    def save(self, item: FeatureViewAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewAdjustment]: ...


@dataclass
class MemoryFeatureViewAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewAdjustment]
    order: list[str]

    def find(self, code: str) -> FeatureViewAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewAdjustment) -> None:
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

    def list(self) -> list[FeatureViewAdjustment]:
        out: list[FeatureViewAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_adjustment_store() -> FeatureViewAdjustmentStore:
    return MemoryFeatureViewAdjustmentStore(items={}, order=[])


@dataclass
class CachedFeatureViewAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewAdjustmentStore
    entries: dict[str, FeatureViewAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewAdjustment]:
        return self.inner.list()


def new_cached_feature_view_adjustment_store(
    inner: MemoryFeatureViewAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewAdjustmentStore:
    return CachedFeatureViewAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewAdjustmentQuery:
    """Selects feature view adjustments. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewAdjustment]) -> list[FeatureViewAdjustment]:
        matched: list[FeatureViewAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_adjustments(
    store: FeatureViewAdjustmentStore,
    query: FeatureViewAdjustmentQuery,
) -> list[FeatureViewAdjustment]:
    return query.apply(store.list())


class FeatureViewAdjustmentAdjuster(Protocol):
    """One step of the feature view adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewAdjustment, value: float) -> float: ...


@dataclass
class RoundingFeatureViewAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFeatureViewAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFeatureViewAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFeatureViewAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFeatureViewAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewAdjustmentEngine:
    """Runs the feature view adjustment steps in order and keeps a trace of each."""

    steps: list[FeatureViewAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewAdjustment) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_adjustment_engine(flags: Registry) -> FeatureViewAdjustmentEngine:
    return FeatureViewAdjustmentEngine(
        steps=[RoundingFeatureViewAdjustmentAdjuster(step=0.25), PercentFeatureViewAdjustmentAdjuster(percent=-16.5), TieredFeatureViewAdjustmentAdjuster(bounds=[4084.0, 9580.0], rates=[0.98, 0.97]), CapFeatureViewAdjustmentAdjuster(cap=47659.0), FlaggedFeatureViewAdjustmentAdjuster(flags=flags, flag="feature-view-adjustment-primary", percent=0.9)],
        trace=[],
        floor=3.0,
        ceiling=93551.6,
    )


def classify_feature_view_adjustment(score: float) -> str:
    """Names the band a feature view adjustment score falls in."""
    if score < 17.6:
        return "elevated"
    if score < 33.1:
        return "critical"
    if score < 42.4:
        return "low"
    if score < 56.6:
        return "ok"
    return "medium"


def probe_feature_view_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def feature_view_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
