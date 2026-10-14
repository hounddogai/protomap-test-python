"""Metric segments: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class MetricSegmentStatus(StrEnum):
    """Where a metric segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MetricSegment:
    """A metric segment. Its code is unique within a tenant."""

    code: str
    name: str
    channel: str
    limit: int
    segment: str
    revision: int
    schema_version: int
    partition: str
    job_id: str
    status: MetricSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MetricSegmentStatus) -> bool:
        match self.status:
            case MetricSegmentStatus.REQUESTED:
                return next_ == MetricSegmentStatus.EXPIRED
            case MetricSegmentStatus.GRANTED:
                match next_:
                    case MetricSegmentStatus.REVOKED | MetricSegmentStatus.EXPIRED:
                        return True
                return False
            case MetricSegmentStatus.REVOKED:
                match next_:
                    case MetricSegmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'metric segment'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.schema_version) + float(self.limit), 2)

    def copy(self) -> MetricSegment:
        return MetricSegment(
            code=self.code,
            name=self.name,
            channel=self.channel,
            limit=self.limit,
            segment=self.segment,
            revision=self.revision,
            schema_version=self.schema_version,
            partition=self.partition,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_metric_segment(code: str, name: str) -> MetricSegment:
    """Starts a metric segment in status requested."""
    return MetricSegment(
        code=code,
        name=name,
        channel="",
        limit=0,
        segment="",
        revision=0,
        schema_version=0,
        partition="",
        job_id="",
        status=MetricSegmentStatus.REQUESTED,
    )


class MetricSegmentRule(Protocol):
    """A rule a metric segment must pass. Check returns its problems, or none."""

    def check(self, item: MetricSegment) -> list[str]: ...


@dataclass
class MetricSegmentRequiredCodeRule:
    message: str

    def check(self, item: MetricSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricSegmentRequiredSegmentRule:
    message: str

    def check(self, item: MetricSegment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricSegmentRequiredChannelRule:
    message: str

    def check(self, item: MetricSegment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricSegmentRequiredNameRule:
    message: str

    def check(self, item: MetricSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricSegmentValidator:
    """Runs every rule of a metric segment."""

    rules: list[MetricSegmentRule]

    def validate(self, item: MetricSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_segment_validator() -> MetricSegmentValidator:
    return MetricSegmentValidator(
        rules=[MetricSegmentRequiredCodeRule(message="metric segment needs a value"), MetricSegmentRequiredSegmentRule(message="metric segment needs this field"), MetricSegmentRequiredChannelRule(message="metric segment needs an entry"), MetricSegmentRequiredNameRule(message="metric segment needs this field")],
    )


class MetricSegmentStore(Protocol):
    """Keeps metric segments by code."""

    def find(self, code: str) -> MetricSegment | None: ...

    def save(self, item: MetricSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricSegment]: ...


@dataclass
class MemoryMetricSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricSegment]
    order: list[str]

    def find(self, code: str) -> MetricSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricSegment) -> None:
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

    def list(self) -> list[MetricSegment]:
        out: list[MetricSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_segment_store() -> MetricSegmentStore:
    return MemoryMetricSegmentStore(items={}, order=[])


@dataclass
class CachedMetricSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricSegmentStore
    entries: dict[str, MetricSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricSegment]:
        return self.inner.list()


def new_cached_metric_segment_store(inner: MemoryMetricSegmentStore, ttl: int, clock: Clock) -> MetricSegmentStore:
    return CachedMetricSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricSegmentQuery:
    """Selects metric segments. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricSegment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricSegment]) -> list[MetricSegment]:
        matched: list[MetricSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_segments(store: MetricSegmentStore, query: MetricSegmentQuery) -> list[MetricSegment]:
    return query.apply(store.list())


class MetricSegmentModifier(Protocol):
    """One step of the metric segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricSegment, value: float) -> float: ...


@dataclass
class PercentMetricSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMetricSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMetricSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MetricSegmentRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: MetricSegment, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class ChannelMetricSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: MetricSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingMetricSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MetricSegmentEngine:
    """Runs the metric segment steps in order and keeps a trace of each."""

    steps: list[MetricSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricSegment) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[MetricSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_segment_engine() -> MetricSegmentEngine:
    return MetricSegmentEngine(
        steps=[PercentMetricSegmentAdjuster(percent=16.2), MinimumMetricSegmentAdjuster(minimum=38.8), TieredMetricSegmentAdjuster(bounds=[71.0, 2450.0, 4484.0, 6143.0], rates=[1.18, 0.82, 0.98, 0.97]), MetricSegmentRevisionOffsetAdjuster(weight=1.55), ChannelMetricSegmentAdjuster(factors={"central": 0.87, "south": 0.91}), RoundingMetricSegmentAdjuster(step=0.5)],
        trace=[],
        floor=2.5,
        ceiling=71851.2,
    )


@dataclass
class MetricSegmentView:
    """How screens and exports show a metric segment."""

    code_text: str
    name: str
    channel: str
    limit: str
    segment: str
    revision: str
    schema_version_text: str
    partition: str
    job_id: str
    status_label: str


def to_metric_segment_view(item: MetricSegment) -> MetricSegmentView:
    return MetricSegmentView(
        code_text=truncate(item.code, 40),
        name=item.name,
        channel=truncate(item.channel, 120),
        limit=str(item.limit),
        segment=item.segment,
        revision=str(item.revision),
        schema_version_text=str(item.schema_version),
        partition=item.partition,
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_metric_segment_views(items: list[MetricSegment]) -> list[MetricSegmentView]:
    views: list[MetricSegmentView] = []
    for item in items:
        views.append(to_metric_segment_view(item))
    return views


def sum_metric_segment_view(view: MetricSegmentView) -> float:
    parsed_limit = int(view.limit)
    parsed_revision = int(view.revision)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_limit) + float(parsed_revision) + float(parsed_schema_version)


@dataclass
class MetricSegmentDesk:
    """Moves metric segments through their life cycle and keeps a journal of what it did."""

    store: MetricSegmentStore
    validator: MetricSegmentValidator
    clock: Clock
    journal: list[str]
    engine: MetricSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricSegmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricSegmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_metric_segment_desk(store: MetricSegmentStore, clock: Clock) -> MetricSegmentDesk:
    return MetricSegmentDesk(
        store=store,
        validator=default_metric_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_segment_engine(),
    )


def metric_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def metric_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29408.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29408.0:
            break
        spent += amount
        accepted += 1
    return accepted


def metric_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_metric_segment(score: float) -> str:
    """Names the band a metric segment score falls in."""
    if score < 38.7:
        return "critical"
    if score < 44.3:
        return "minimal"
    if score < 57.1:
        return "low"
    return "high"
