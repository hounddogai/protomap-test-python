"""Default topic segments: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultTopicSegmentStatus(StrEnum):
    """Where a default topic segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultTopicSegment:
    """The record of a default topic segment and its current status."""

    code: str
    label: str
    owner_id: str
    limit: int
    watermark: int
    schema_version: int
    sequence: int
    segment: str
    source: str
    status: DefaultTopicSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTopicSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultTopicSegmentStatus) -> bool:
        match self.status:
            case DefaultTopicSegmentStatus.IDLE:
                return next_ == DefaultTopicSegmentStatus.DRAINING
            case DefaultTopicSegmentStatus.WARMING:
                return next_ == DefaultTopicSegmentStatus.DRAINING or next_ == DefaultTopicSegmentStatus.STOPPED
            case DefaultTopicSegmentStatus.READY:
                match next_:
                    case DefaultTopicSegmentStatus.DRAINING | DefaultTopicSegmentStatus.STOPPED:
                        return True
                return False
            case DefaultTopicSegmentStatus.DRAINING:
                return next_ == DefaultTopicSegmentStatus.STOPPED
        return False

    def move_to(self, next_: DefaultTopicSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default topic segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'default topic segment'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.watermark) - float(self.limit), 2)

    def copy(self) -> DefaultTopicSegment:
        return DefaultTopicSegment(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            limit=self.limit,
            watermark=self.watermark,
            schema_version=self.schema_version,
            sequence=self.sequence,
            segment=self.segment,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_topic_segment(code: str, label: str) -> DefaultTopicSegment:
    """Starts a default topic segment in status idle."""
    return DefaultTopicSegment(
        code=code,
        label=label,
        owner_id="",
        limit=0,
        watermark=0,
        schema_version=0,
        sequence=0,
        segment="",
        source="",
        status=DefaultTopicSegmentStatus.IDLE,
    )


class DefaultTopicSegmentRule(Protocol):
    """A rule a default topic segment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTopicSegment) -> list[str]: ...


@dataclass
class DefaultTopicSegmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: DefaultTopicSegment) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class DefaultTopicSegmentRequiredLabelRule:
    message: str

    def check(self, item: DefaultTopicSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTopicSegmentSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultTopicSegment) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultTopicSegmentCodeLengthRule:
    max_length: int

    def check(self, item: DefaultTopicSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTopicSegmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DefaultTopicSegment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DefaultTopicSegmentCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTopicSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTopicSegmentValidator:
    """Runs every rule of a default topic segment."""

    rules: list[DefaultTopicSegmentRule]

    def validate(self, item: DefaultTopicSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultTopicSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTopicSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_topic_segment_validator() -> DefaultTopicSegmentValidator:
    return DefaultTopicSegmentValidator(
        rules=[DefaultTopicSegmentLimitRangeRule(min=32, max=80), DefaultTopicSegmentRequiredLabelRule(message="default topic segment needs a value"), DefaultTopicSegmentSchemaVersionRangeRule(min=255, max=3600), DefaultTopicSegmentCodeLengthRule(max_length=120), DefaultTopicSegmentSequenceRangeRule(min=120, max=3600), DefaultTopicSegmentCodePrefixRule(prefix="Q")],
    )


class DefaultTopicSegmentStore(Protocol):
    """Keeps default topic segments by code."""

    def find(self, code: str) -> DefaultTopicSegment | None: ...

    def save(self, item: DefaultTopicSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTopicSegment]: ...


@dataclass
class MemoryDefaultTopicSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTopicSegment]
    order: list[str]

    def find(self, code: str) -> DefaultTopicSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTopicSegment) -> None:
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

    def list(self) -> list[DefaultTopicSegment]:
        out: list[DefaultTopicSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_topic_segment_store() -> DefaultTopicSegmentStore:
    return MemoryDefaultTopicSegmentStore(items={}, order=[])


@dataclass
class CachedDefaultTopicSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTopicSegmentStore
    entries: dict[str, DefaultTopicSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTopicSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTopicSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTopicSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTopicSegment]:
        return self.inner.list()


def new_cached_default_topic_segment_store(
    inner: MemoryDefaultTopicSegmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultTopicSegmentStore:
    return CachedDefaultTopicSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTopicSegmentQuery:
    """Selects default topic segments. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTopicSegment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTopicSegment]) -> list[DefaultTopicSegment]:
        matched: list[DefaultTopicSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_topic_segments(
    store: DefaultTopicSegmentStore,
    query: DefaultTopicSegmentQuery,
) -> list[DefaultTopicSegment]:
    return query.apply(store.list())


class DefaultTopicSegmentModifier(Protocol):
    """One step of the default topic segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTopicSegment, value: float) -> float: ...


@dataclass
class TieredDefaultTopicSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultTopicSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultTopicSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultTopicSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultTopicSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultTopicSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentDefaultTopicSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DefaultTopicSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultTopicSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultTopicSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultTopicSegmentSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: DefaultTopicSegment, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class DefaultTopicSegmentEngine:
    """Runs the default topic segment steps in order and keeps a trace of each."""

    steps: list[DefaultTopicSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultTopicSegment) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultTopicSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_topic_segment_engine() -> DefaultTopicSegmentEngine:
    return DefaultTopicSegmentEngine(
        steps=[TieredDefaultTopicSegmentAdjuster(bounds=[1287.0, 3265.0, 6822.0, 9163.0], rates=[1.2, 0.88, 0.93, 0.92]), MinimumDefaultTopicSegmentAdjuster(minimum=13.5), CapDefaultTopicSegmentAdjuster(cap=15492.0), SegmentDefaultTopicSegmentAdjuster(factors={"north": 1.21, "retail": 1.34}), RoundingDefaultTopicSegmentAdjuster(step=0.1), DefaultTopicSegmentSequenceOffsetAdjuster(weight=1.21)],
        trace=[],
        floor=3.4,
        ceiling=60855.1,
    )


@dataclass
class DefaultTopicSegmentReport:
    """Totals of default topic segments by segment."""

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


def build_default_topic_segment_report(
    title: str,
    items: list[DefaultTopicSegment],
    clock: Clock,
) -> DefaultTopicSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultTopicSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultTopicSegmentDesk:
    """Moves default topic segments through their life cycle and keeps a journal of what it did."""

    store: DefaultTopicSegmentStore
    validator: DefaultTopicSegmentValidator
    clock: Clock
    journal: list[str]
    engine: DefaultTopicSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default topic segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTopicSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default topic segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTopicSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default topic segment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_default_topic_segment_desk(store: DefaultTopicSegmentStore, clock: Clock) -> DefaultTopicSegmentDesk:
    return DefaultTopicSegmentDesk(
        store=store,
        validator=default_default_topic_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_default_topic_segment_engine(),
    )


def default_topic_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def default_topic_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_topic_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-topic-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
