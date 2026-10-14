"""Rolling topic adjustments: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.draft.topic_override import TopicOverride, classify_topic_override
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RollingTopicAdjustmentStatus(StrEnum):
    """Where a rolling topic adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingTopicAdjustment:
    """One rolling topic adjustment, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    notes: str
    version: int
    unit: str
    status: RollingTopicAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTopicAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingTopicAdjustmentStatus) -> bool:
        match self.status:
            case RollingTopicAdjustmentStatus.REQUESTED:
                match next_:
                    case RollingTopicAdjustmentStatus.REVOKED:
                        return True
                return False
            case RollingTopicAdjustmentStatus.GRANTED:
                return next_ == RollingTopicAdjustmentStatus.REVOKED
            case RollingTopicAdjustmentStatus.REVOKED:
                return next_ == RollingTopicAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: RollingTopicAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling topic adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> RollingTopicAdjustment:
        return RollingTopicAdjustment(
            code=self.code,
            label=self.label,
            channel=self.channel,
            notes=self.notes,
            version=self.version,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_topic_adjustment(code: str, label: str) -> RollingTopicAdjustment:
    """Starts a rolling topic adjustment in status requested."""
    return RollingTopicAdjustment(
        code=code,
        label=label,
        channel="",
        notes="",
        version=0,
        unit="",
        status=RollingTopicAdjustmentStatus.REQUESTED,
    )


class RollingTopicAdjustmentRule(Protocol):
    """A rule a rolling topic adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RollingTopicAdjustment) -> list[str]: ...


@dataclass
class RollingTopicAdjustmentRequiredNotesRule:
    message: str

    def check(self, item: RollingTopicAdjustment) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTopicAdjustmentAllowedUnitRule:
    allowed: list[str]

    def check(self, item: RollingTopicAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is out of range"]
        return []


@dataclass
class RollingTopicAdjustmentChannelLengthRule:
    max_length: int

    def check(self, item: RollingTopicAdjustment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicAdjustmentValidator:
    """Runs every rule of a rolling topic adjustment."""

    rules: list[RollingTopicAdjustmentRule]

    def validate(self, item: RollingTopicAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingTopicAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTopicAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_topic_adjustment_validator() -> RollingTopicAdjustmentValidator:
    return RollingTopicAdjustmentValidator(
        rules=[RollingTopicAdjustmentRequiredNotesRule(message="rolling topic adjustment needs this field"), RollingTopicAdjustmentAllowedUnitRule(allowed=[]), RollingTopicAdjustmentChannelLengthRule(max_length=1000)],
    )


class RollingTopicAdjustmentStore(Protocol):
    """Keeps rolling topic adjustments by code."""

    def find(self, code: str) -> RollingTopicAdjustment | None: ...

    def save(self, item: RollingTopicAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTopicAdjustment]: ...


@dataclass
class MemoryRollingTopicAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTopicAdjustment]
    order: list[str]

    def find(self, code: str) -> RollingTopicAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTopicAdjustment) -> None:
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

    def list(self) -> list[RollingTopicAdjustment]:
        out: list[RollingTopicAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_topic_adjustment_store() -> RollingTopicAdjustmentStore:
    return MemoryRollingTopicAdjustmentStore(items={}, order=[])


@dataclass
class CachedRollingTopicAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTopicAdjustmentStore
    entries: dict[str, RollingTopicAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTopicAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTopicAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTopicAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTopicAdjustment]:
        return self.inner.list()


def new_cached_rolling_topic_adjustment_store(
    inner: MemoryRollingTopicAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RollingTopicAdjustmentStore:
    return CachedRollingTopicAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingTopicAdjustmentQuery:
    """Selects rolling topic adjustments. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTopicAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTopicAdjustment]) -> list[RollingTopicAdjustment]:
        matched: list[RollingTopicAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_topic_adjustments(
    store: RollingTopicAdjustmentStore,
    query: RollingTopicAdjustmentQuery,
) -> list[RollingTopicAdjustment]:
    return query.apply(store.list())


class RollingTopicAdjustmentAdjuster(Protocol):
    """One step of the rolling topic adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTopicAdjustment, value: float) -> float: ...


@dataclass
class FlaggedRollingTopicAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingTopicAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingTopicAdjustmentVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: RollingTopicAdjustment, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumRollingTopicAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingTopicAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelRollingTopicAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RollingTopicAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRollingTopicAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingTopicAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingTopicAdjustmentEngine:
    """Runs the rolling topic adjustment steps in order and keeps a trace of each."""

    steps: list[RollingTopicAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingTopicAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingTopicAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_topic_adjustment_engine(flags: Registry) -> RollingTopicAdjustmentEngine:
    return RollingTopicAdjustmentEngine(
        steps=[FlaggedRollingTopicAdjustmentAdjuster(flags=flags, flag="rolling-topic-adjustment-regional", percent=-7.0), RollingTopicAdjustmentVersionOffsetAdjuster(weight=1.63), MinimumRollingTopicAdjustmentAdjuster(minimum=10.7), ChannelRollingTopicAdjustmentAdjuster(factors={"south": 0.99, "west": 1.04}), RoundingRollingTopicAdjustmentAdjuster(step=0.1)],
        trace=[],
        floor=3.3,
        ceiling=2133.7,
    )


@dataclass
class RollingTopicAdjustmentView:
    """How screens and exports show a rolling topic adjustment."""

    code: str
    label: str
    channel: str
    notes: str
    version_text: str
    unit: str
    status_label: str


def to_rolling_topic_adjustment_view(item: RollingTopicAdjustment) -> RollingTopicAdjustmentView:
    return RollingTopicAdjustmentView(
        code=item.code,
        label=item.label,
        channel=item.channel,
        notes=item.notes,
        version_text=str(item.version),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_topic_adjustment_views(items: list[RollingTopicAdjustment]) -> list[RollingTopicAdjustmentView]:
    views: list[RollingTopicAdjustmentView] = []
    for item in items:
        views.append(to_rolling_topic_adjustment_view(item))
    return views


def sum_rolling_topic_adjustment_view(view: RollingTopicAdjustmentView) -> float:
    parsed_version = int(view.version_text)
    return float(parsed_version)


@dataclass
class RollingTopicAdjustmentWorkflow:
    """Moves rolling topic adjustments through their life cycle and keeps a journal of what it did."""

    store: RollingTopicAdjustmentStore
    validator: RollingTopicAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: RollingTopicAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingTopicAdjustmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingTopicAdjustmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic adjustment {code} not found")
        result = self.engine.evaluate(item)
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


def new_rolling_topic_adjustment_workflow(
    store: RollingTopicAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> RollingTopicAdjustmentWorkflow:
    return RollingTopicAdjustmentWorkflow(
        store=store,
        validator=default_rolling_topic_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_topic_adjustment_engine(flags),
    )


def rolling_topic_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rolling_topic_adjustment(score: float) -> str:
    """Names the band a rolling topic adjustment score falls in."""
    if score < 89.4:
        return "ok"
    if score < 93.7:
        return "critical"
    return "watch"


def merge_rolling_topic_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_topic_overrides_for_adjustment(items: list[TopicOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_rolling_topic_adjustments_from_override(items: list[TopicOverride]) -> list[RollingTopicAdjustment]:
    out: list[RollingTopicAdjustment] = []
    for item in items:
        derived = new_rolling_topic_adjustment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_rolling_topic_adjustment(item: RollingTopicAdjustment) -> str:
    return classify_topic_override(item.measured_value())
