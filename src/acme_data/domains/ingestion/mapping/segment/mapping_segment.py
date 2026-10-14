"""Mapping segments: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingSegmentStatus(StrEnum):
    """Where a mapping segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MappingSegment:
    """A mapping segment. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    channel: str
    amount: float
    status: MappingSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MappingSegmentStatus) -> bool:
        match self.status:
            case MappingSegmentStatus.DRAFT:
                match next_:
                    case MappingSegmentStatus.CLOSED:
                        return True
                return False
            case MappingSegmentStatus.PENDING:
                match next_:
                    case MappingSegmentStatus.ACTIVE | MappingSegmentStatus.SUSPENDED:
                        return True
                return False
            case MappingSegmentStatus.ACTIVE:
                return next_ == MappingSegmentStatus.CLOSED
            case MappingSegmentStatus.SUSPENDED:
                return next_ == MappingSegmentStatus.CLOSED
        return False

    def move_to(self, next_: MappingSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(self.sample_rate * self.amount, 2)

    def copy(self) -> MappingSegment:
        return MappingSegment(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            channel=self.channel,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_mapping_segment(code: str, label: str) -> MappingSegment:
    """Starts a mapping segment in status draft."""
    return MappingSegment(
        code=code,
        label=label,
        sample_rate=0.0,
        channel="",
        amount=0.0,
        status=MappingSegmentStatus.DRAFT,
    )


class MappingSegmentRule(Protocol):
    """A rule a mapping segment must pass. Check returns its problems, or none."""

    def check(self, item: MappingSegment) -> list[str]: ...


@dataclass
class MappingSegmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: MappingSegment) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class MappingSegmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: MappingSegment) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingSegmentRequiredCodeRule:
    message: str

    def check(self, item: MappingSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingSegmentCodeLengthRule:
    max_length: int

    def check(self, item: MappingSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingSegmentRequiredChannelRule:
    message: str

    def check(self, item: MappingSegment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingSegmentValidator:
    """Runs every rule of a mapping segment."""

    rules: list[MappingSegmentRule]

    def validate(self, item: MappingSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_segment_validator() -> MappingSegmentValidator:
    return MappingSegmentValidator(
        rules=[MappingSegmentSampleRateRangeRule(min=4.8, max=2008.0), MappingSegmentAmountRangeRule(min=7.7, max=1450.8), MappingSegmentRequiredCodeRule(message="mapping segment needs a value"), MappingSegmentCodeLengthRule(max_length=32), MappingSegmentRequiredChannelRule(message="mapping segment needs this field")],
    )


class MappingSegmentStore(Protocol):
    """Keeps mapping segments by code."""

    def find(self, code: str) -> MappingSegment | None: ...

    def save(self, item: MappingSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingSegment]: ...


@dataclass
class MemoryMappingSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingSegment]
    order: list[str]

    def find(self, code: str) -> MappingSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingSegment) -> None:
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

    def list(self) -> list[MappingSegment]:
        out: list[MappingSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_segment_store() -> MappingSegmentStore:
    return MemoryMappingSegmentStore(items={}, order=[])


@dataclass
class CachedMappingSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingSegmentStore
    entries: dict[str, MappingSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingSegment]:
        return self.inner.list()


def new_cached_mapping_segment_store(
    inner: MemoryMappingSegmentStore,
    ttl: int,
    clock: Clock,
) -> MappingSegmentStore:
    return CachedMappingSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingSegmentQuery:
    """Selects mapping segments. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingSegment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingSegment]) -> list[MappingSegment]:
        matched: list[MappingSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_segments(store: MappingSegmentStore, query: MappingSegmentQuery) -> list[MappingSegment]:
    return query.apply(store.list())


class MappingSegmentStep(Protocol):
    """One step of the mapping segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingSegment, value: float) -> float: ...


@dataclass
class ChannelMappingSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: MappingSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMappingSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentMappingSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMappingSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredMappingSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MappingSegmentEngine:
    """Runs the mapping segment steps in order and keeps a trace of each."""

    steps: list[MappingSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingSegment) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[MappingSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_segment_engine() -> MappingSegmentEngine:
    return MappingSegmentEngine(
        steps=[ChannelMappingSegmentAdjuster(factors={"retail": 0.77, "north": 1.34}), MinimumMappingSegmentAdjuster(minimum=14.6), PercentMappingSegmentAdjuster(percent=-8.7), CapMappingSegmentAdjuster(cap=20201.0), TieredMappingSegmentAdjuster(bounds=[1725.0, 4468.0], rates=[0.91, 0.96])],
        trace=[],
        floor=0.7,
        ceiling=45596.9,
    )


@dataclass
class MappingSegmentView:
    """How screens and exports show a mapping segment."""

    code: str
    label_text: str
    sample_rate: str
    channel: str
    amount: str
    status_label: str


def to_mapping_segment_view(item: MappingSegment) -> MappingSegmentView:
    return MappingSegmentView(
        code=truncate(item.code, 64),
        label_text=item.label,
        sample_rate=format(item.sample_rate, ".2f"),
        channel=item.channel,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_segment_views(items: list[MappingSegment]) -> list[MappingSegmentView]:
    views: list[MappingSegmentView] = []
    for item in items:
        views.append(to_mapping_segment_view(item))
    return views


def sum_mapping_segment_view(view: MappingSegmentView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_amount = float(view.amount)
    return parsed_sample_rate + parsed_amount


@dataclass
class MappingSegmentReport:
    """Totals of mapping segments by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_mapping_segment_report(title: str, items: list[MappingSegment], clock: Clock) -> MappingSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return MappingSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_mapping_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def mapping_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
