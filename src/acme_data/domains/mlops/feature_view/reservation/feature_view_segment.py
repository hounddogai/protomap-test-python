"""Feature view segments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FeatureViewSegmentStatus(StrEnum):
    """Where a feature view segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewSegment:
    """A feature view segment as the feature view team keeps it."""

    code: str
    label: str
    created_at: int
    owner_id: str
    score: float
    status: FeatureViewSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewSegmentStatus) -> bool:
        match self.status:
            case FeatureViewSegmentStatus.REQUESTED:
                match next_:
                    case FeatureViewSegmentStatus.REVOKED | FeatureViewSegmentStatus.EXPIRED:
                        return True
                return False
            case FeatureViewSegmentStatus.GRANTED:
                match next_:
                    case FeatureViewSegmentStatus.REVOKED | FeatureViewSegmentStatus.EXPIRED:
                        return True
                return False
            case FeatureViewSegmentStatus.REVOKED:
                return next_ == FeatureViewSegmentStatus.EXPIRED
        return False

    def move_to(self, next_: FeatureViewSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.created_at) - self.score, 2)

    def copy(self) -> FeatureViewSegment:
        return FeatureViewSegment(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            owner_id=self.owner_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_segment(code: str, label: str) -> FeatureViewSegment:
    """Starts a feature view segment in status requested."""
    return FeatureViewSegment(
        code=code,
        label=label,
        created_at=0,
        owner_id="",
        score=0.0,
        status=FeatureViewSegmentStatus.REQUESTED,
    )


class FeatureViewSegmentRule(Protocol):
    """A rule a feature view segment must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewSegment) -> list[str]: ...


@dataclass
class FeatureViewSegmentRequiredLabelRule:
    message: str

    def check(self, item: FeatureViewSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewSegmentLabelLengthRule:
    max_length: int

    def check(self, item: FeatureViewSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewSegmentCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewSegmentCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewSegment) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewSegmentRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FeatureViewSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class FeatureViewSegmentValidator:
    """Runs every rule of a feature view segment."""

    rules: list[FeatureViewSegmentRule]

    def validate(self, item: FeatureViewSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_segment_validator() -> FeatureViewSegmentValidator:
    return FeatureViewSegmentValidator(
        rules=[FeatureViewSegmentRequiredLabelRule(message="feature view segment needs a value"), FeatureViewSegmentLabelLengthRule(max_length=255), FeatureViewSegmentCodePrefixRule(prefix="Q"), FeatureViewSegmentCreatedAtRangeRule(min=16, max=255), FeatureViewSegmentRequiredCodeRule(message="feature view segment needs this field"), FeatureViewSegmentAllowedCodeRule(allowed=[])],
    )


class FeatureViewSegmentStore(Protocol):
    """Keeps feature view segments by code."""

    def find(self, code: str) -> FeatureViewSegment | None: ...

    def save(self, item: FeatureViewSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewSegment]: ...


@dataclass
class MemoryFeatureViewSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewSegment]
    order: list[str]

    def find(self, code: str) -> FeatureViewSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewSegment) -> None:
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

    def list(self) -> list[FeatureViewSegment]:
        out: list[FeatureViewSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_segment_store() -> FeatureViewSegmentStore:
    return MemoryFeatureViewSegmentStore(items={}, order=[])


@dataclass
class CachedFeatureViewSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewSegmentStore
    entries: dict[str, FeatureViewSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewSegment]:
        return self.inner.list()


def new_cached_feature_view_segment_store(
    inner: MemoryFeatureViewSegmentStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewSegmentStore:
    return CachedFeatureViewSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewSegmentQuery:
    """Selects feature view segments. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewSegment]) -> list[FeatureViewSegment]:
        matched: list[FeatureViewSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_segments(
    store: FeatureViewSegmentStore,
    query: FeatureViewSegmentQuery,
) -> list[FeatureViewSegment]:
    return query.apply(store.list())


class FeatureViewSegmentFactor(Protocol):
    """One step of the feature view segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewSegment, value: float) -> float: ...


@dataclass
class LabelFeatureViewSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FeatureViewSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFeatureViewSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFeatureViewSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFeatureViewSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredFeatureViewSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFeatureViewSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewSegmentEngine:
    """Runs the feature view segment steps in order and keeps a trace of each."""

    steps: list[FeatureViewSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FeatureViewSegment) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_feature_view_segment_engine(flags: Registry) -> FeatureViewSegmentEngine:
    return FeatureViewSegmentEngine(
        steps=[LabelFeatureViewSegmentAdjuster(factors={"online": 1.19, "east": 0.78, "south": 1.26}), RoundingFeatureViewSegmentAdjuster(step=0.5), MinimumFeatureViewSegmentAdjuster(minimum=28.2), CapFeatureViewSegmentAdjuster(cap=39831.0), TieredFeatureViewSegmentAdjuster(bounds=[1954.0, 1963.0, 5123.0, 7155.0], rates=[0.9, 1.14, 0.95, 0.98]), FlaggedFeatureViewSegmentAdjuster(flags=flags, flag="feature-view-segment-pending", percent=7.0)],
        trace=[],
        floor=2.4,
        ceiling=93946.3,
    )


@dataclass
class FeatureViewSegmentView:
    """How screens and exports show a feature view segment."""

    code: str
    label_text: str
    created_at: str
    owner_id: str
    score: str
    status_label: str


def to_feature_view_segment_view(item: FeatureViewSegment) -> FeatureViewSegmentView:
    return FeatureViewSegmentView(
        code=truncate(item.code, 64),
        label_text=item.label,
        created_at=str(item.created_at),
        owner_id=truncate(item.owner_id, 64),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_segment_views(items: list[FeatureViewSegment]) -> list[FeatureViewSegmentView]:
    views: list[FeatureViewSegmentView] = []
    for item in items:
        views.append(to_feature_view_segment_view(item))
    return views


def sum_feature_view_segment_view(view: FeatureViewSegmentView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_score = float(view.score)
    return float(parsed_created_at) + parsed_score


def feature_view_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_feature_view_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def feature_view_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
