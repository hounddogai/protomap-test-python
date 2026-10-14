"""Capped certification segments: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCertificationSegmentStatus(StrEnum):
    """Where a capped certification segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedCertificationSegment:
    """A capped certification segment as the certification team keeps it."""

    code: str
    name: str
    minimum: float
    maximum: float
    quantity: int
    channel: str
    title: str
    status: CappedCertificationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCertificationSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedCertificationSegmentStatus) -> bool:
        match self.status:
            case CappedCertificationSegmentStatus.IDLE:
                return next_ == CappedCertificationSegmentStatus.DRAINING or next_ == CappedCertificationSegmentStatus.STOPPED
            case CappedCertificationSegmentStatus.WARMING:
                return next_ == CappedCertificationSegmentStatus.DRAINING or next_ == CappedCertificationSegmentStatus.STOPPED
            case CappedCertificationSegmentStatus.READY:
                return next_ == CappedCertificationSegmentStatus.DRAINING
            case CappedCertificationSegmentStatus.DRAINING:
                match next_:
                    case CappedCertificationSegmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCertificationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped certification segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.quantity) - self.maximum, 2)

    def copy(self) -> CappedCertificationSegment:
        return CappedCertificationSegment(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            maximum=self.maximum,
            quantity=self.quantity,
            channel=self.channel,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_certification_segment(code: str, name: str) -> CappedCertificationSegment:
    """Starts a capped certification segment in status idle."""
    return CappedCertificationSegment(
        code=code,
        name=name,
        minimum=0.0,
        maximum=0.0,
        quantity=0,
        channel="",
        title="",
        status=CappedCertificationSegmentStatus.IDLE,
    )


class CappedCertificationSegmentRule(Protocol):
    """A rule a capped certification segment must pass. Check returns its problems, or none."""

    def check(self, item: CappedCertificationSegment) -> list[str]: ...


@dataclass
class CappedCertificationSegmentMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CappedCertificationSegment) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class CappedCertificationSegmentCodePrefixRule:
    prefix: str

    def check(self, item: CappedCertificationSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCertificationSegmentRequiredChannelRule:
    message: str

    def check(self, item: CappedCertificationSegment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCertificationSegmentValidator:
    """Runs every rule of a capped certification segment."""

    rules: list[CappedCertificationSegmentRule]

    def validate(self, item: CappedCertificationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCertificationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCertificationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_certification_segment_validator() -> CappedCertificationSegmentValidator:
    return CappedCertificationSegmentValidator(
        rules=[CappedCertificationSegmentMinimumRangeRule(min=7.5, max=2583.6), CappedCertificationSegmentCodePrefixRule(prefix="ACM"), CappedCertificationSegmentRequiredChannelRule(message="capped certification segment needs this field")],
    )


class CappedCertificationSegmentStore(Protocol):
    """Keeps capped certification segments by code."""

    def find(self, code: str) -> CappedCertificationSegment | None: ...

    def save(self, item: CappedCertificationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCertificationSegment]: ...


@dataclass
class MemoryCappedCertificationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCertificationSegment]
    order: list[str]

    def find(self, code: str) -> CappedCertificationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCertificationSegment) -> None:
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

    def list(self) -> list[CappedCertificationSegment]:
        out: list[CappedCertificationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_certification_segment_store() -> CappedCertificationSegmentStore:
    return MemoryCappedCertificationSegmentStore(items={}, order=[])


@dataclass
class CachedCappedCertificationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCertificationSegmentStore
    entries: dict[str, CappedCertificationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCertificationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCertificationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCertificationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCertificationSegment]:
        return self.inner.list()


def new_cached_capped_certification_segment_store(
    inner: MemoryCappedCertificationSegmentStore,
    ttl: int,
    clock: Clock,
) -> CappedCertificationSegmentStore:
    return CachedCappedCertificationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCertificationSegmentQuery:
    """Selects capped certification segments. Empty fields match all."""

    channel: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCertificationSegment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCertificationSegment]) -> list[CappedCertificationSegment]:
        matched: list[CappedCertificationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_certification_segments(
    store: CappedCertificationSegmentStore,
    query: CappedCertificationSegmentQuery,
) -> list[CappedCertificationSegment]:
    return query.apply(store.list())


class CappedCertificationSegmentModifier(Protocol):
    """One step of the capped certification segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCertificationSegment, value: float) -> float: ...


@dataclass
class CappedCertificationSegmentMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: CappedCertificationSegment, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RoundingCappedCertificationSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCertificationSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCappedCertificationSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCertificationSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedCertificationSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCertificationSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedCertificationSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCertificationSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedCertificationSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCertificationSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedCertificationSegmentEngine:
    """Runs the capped certification segment steps in order and keeps a trace of each."""

    steps: list[CappedCertificationSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedCertificationSegment) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[CappedCertificationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_certification_segment_engine(flags: Registry) -> CappedCertificationSegmentEngine:
    return CappedCertificationSegmentEngine(
        steps=[CappedCertificationSegmentMaximumOffsetAdjuster(weight=1.51), RoundingCappedCertificationSegmentAdjuster(step=0.25), MinimumCappedCertificationSegmentAdjuster(minimum=22.9), PercentCappedCertificationSegmentAdjuster(percent=-7.6), FlaggedCappedCertificationSegmentAdjuster(flags=flags, flag="capped-certification-segment-legacy", percent=9.8), TieredCappedCertificationSegmentAdjuster(bounds=[4587.0, 5340.0, 8932.0], rates=[0.84, 1.12, 0.94])],
        trace=[],
        floor=0.5,
        ceiling=36878.8,
    )


@dataclass
class CappedCertificationSegmentView:
    """How screens and exports show a capped certification segment."""

    code: str
    name_text: str
    minimum: str
    maximum_text: str
    quantity: str
    channel: str
    title: str
    status_label: str


def to_capped_certification_segment_view(item: CappedCertificationSegment) -> CappedCertificationSegmentView:
    return CappedCertificationSegmentView(
        code=item.code,
        name_text=item.name,
        minimum=format(item.minimum, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        quantity=str(item.quantity),
        channel=item.channel,
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_capped_certification_segment_views(
    items: list[CappedCertificationSegment],
) -> list[CappedCertificationSegmentView]:
    views: list[CappedCertificationSegmentView] = []
    for item in items:
        views.append(to_capped_certification_segment_view(item))
    return views


def sum_capped_certification_segment_view(view: CappedCertificationSegmentView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_maximum = float(view.maximum_text)
    parsed_quantity = int(view.quantity)
    return parsed_minimum + parsed_maximum + float(parsed_quantity)


@dataclass
class CappedCertificationSegmentReport:
    """Totals of capped certification segments by channel."""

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


def build_capped_certification_segment_report(
    title: str,
    items: list[CappedCertificationSegment],
    clock: Clock,
) -> CappedCertificationSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedCertificationSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_certification_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def capped_certification_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
