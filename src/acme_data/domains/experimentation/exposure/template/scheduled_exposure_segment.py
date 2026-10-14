"""Scheduled exposure segments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledExposureSegmentStatus(StrEnum):
    """Where a scheduled exposure segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledExposureSegment:
    """One scheduled exposure segment, with what the planners need to act on it."""

    code: str
    name: str
    active: bool
    revision: int
    contact_email: str
    watermark: int
    sample_rate: float
    row_count: int
    timezone: str
    status: ScheduledExposureSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExposureSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExposureSegmentStatus) -> bool:
        match self.status:
            case ScheduledExposureSegmentStatus.CREATED:
                return next_ == ScheduledExposureSegmentStatus.VALIDATED
            case ScheduledExposureSegmentStatus.VALIDATED:
                return next_ == ScheduledExposureSegmentStatus.RETIRED
            case ScheduledExposureSegmentStatus.PUBLISHED:
                return next_ == ScheduledExposureSegmentStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledExposureSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled exposure segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'scheduled exposure segment'} {self.code}"

    def effective_load(self) -> float:
        return round(self.sample_rate + float(self.revision), 2)

    def copy(self) -> ScheduledExposureSegment:
        return ScheduledExposureSegment(
            code=self.code,
            name=self.name,
            active=self.active,
            revision=self.revision,
            contact_email=self.contact_email,
            watermark=self.watermark,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_exposure_segment(code: str, name: str) -> ScheduledExposureSegment:
    """Starts a scheduled exposure segment in status created."""
    return ScheduledExposureSegment(
        code=code,
        name=name,
        active=False,
        revision=0,
        contact_email="",
        watermark=0,
        sample_rate=0.0,
        row_count=0,
        timezone="",
        status=ScheduledExposureSegmentStatus.CREATED,
    )


class ScheduledExposureSegmentRule(Protocol):
    """A rule a scheduled exposure segment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExposureSegment) -> list[str]: ...


@dataclass
class ScheduledExposureSegmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExposureSegment) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ScheduledExposureSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledExposureSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ScheduledExposureSegmentRequiredNameRule:
    message: str

    def check(self, item: ScheduledExposureSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExposureSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledExposureSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExposureSegmentValidator:
    """Runs every rule of a scheduled exposure segment."""

    rules: list[ScheduledExposureSegmentRule]

    def validate(self, item: ScheduledExposureSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExposureSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExposureSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_exposure_segment_validator() -> ScheduledExposureSegmentValidator:
    return ScheduledExposureSegmentValidator(
        rules=[ScheduledExposureSegmentRowCountRangeRule(min=80, max=120), ScheduledExposureSegmentAllowedCodeRule(allowed=["tiered", "seasonal"]), ScheduledExposureSegmentRequiredNameRule(message="scheduled exposure segment needs this field"), ScheduledExposureSegmentCodeLengthRule(max_length=64)],
    )


class ScheduledExposureSegmentStore(Protocol):
    """Keeps scheduled exposure segments by code."""

    def find(self, code: str) -> ScheduledExposureSegment | None: ...

    def save(self, item: ScheduledExposureSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExposureSegment]: ...


@dataclass
class MemoryScheduledExposureSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExposureSegment]
    order: list[str]

    def find(self, code: str) -> ScheduledExposureSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExposureSegment) -> None:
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

    def list(self) -> list[ScheduledExposureSegment]:
        out: list[ScheduledExposureSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_exposure_segment_store() -> ScheduledExposureSegmentStore:
    return MemoryScheduledExposureSegmentStore(items={}, order=[])


@dataclass
class CachedScheduledExposureSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExposureSegmentStore
    entries: dict[str, ScheduledExposureSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExposureSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExposureSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExposureSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExposureSegment]:
        return self.inner.list()


def new_cached_scheduled_exposure_segment_store(
    inner: MemoryScheduledExposureSegmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExposureSegmentStore:
    return CachedScheduledExposureSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExposureSegmentQuery:
    """Selects scheduled exposure segments. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExposureSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExposureSegment]) -> list[ScheduledExposureSegment]:
        matched: list[ScheduledExposureSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_exposure_segments(
    store: ScheduledExposureSegmentStore,
    query: ScheduledExposureSegmentQuery,
) -> list[ScheduledExposureSegment]:
    return query.apply(store.list())


class ScheduledExposureSegmentModifier(Protocol):
    """One step of the scheduled exposure segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExposureSegment, value: float) -> float: ...


@dataclass
class TieredScheduledExposureSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledExposureSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledExposureSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledExposureSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledExposureSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExposureSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledExposureSegmentSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ScheduledExposureSegment, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class NameScheduledExposureSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledExposureSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledExposureSegmentEngine:
    """Runs the scheduled exposure segment steps in order and keeps a trace of each."""

    steps: list[ScheduledExposureSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledExposureSegment) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ScheduledExposureSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_exposure_segment_engine() -> ScheduledExposureSegmentEngine:
    return ScheduledExposureSegmentEngine(
        steps=[TieredScheduledExposureSegmentAdjuster(bounds=[1060.0, 6473.0, 8345.0, 8580.0], rates=[1.05, 1.03, 0.97, 0.94]), RoundingScheduledExposureSegmentAdjuster(step=0.1), CapScheduledExposureSegmentAdjuster(cap=19122.0), ScheduledExposureSegmentSampleRateOffsetAdjuster(weight=1.94), NameScheduledExposureSegmentAdjuster(factors={"online": 1.39, "west": 1.36, "east": 1.19})],
        trace=[],
        floor=0.3,
        ceiling=37933.6,
    )


@dataclass
class ScheduledExposureSegmentView:
    """How screens and exports show a scheduled exposure segment."""

    code: str
    name_text: str
    active: str
    revision_text: str
    contact_email_text: str
    watermark_text: str
    sample_rate: str
    row_count_text: str
    timezone_text: str
    status_label: str


def to_scheduled_exposure_segment_view(item: ScheduledExposureSegment) -> ScheduledExposureSegmentView:
    return ScheduledExposureSegmentView(
        code=truncate(item.code, 120),
        name_text=item.name,
        active=f"{item.active}",
        revision_text=str(item.revision),
        contact_email_text=truncate(item.contact_email, 40),
        watermark_text=str(item.watermark),
        sample_rate=format(item.sample_rate, ".2f"),
        row_count_text=str(item.row_count),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_exposure_segment_views(
    items: list[ScheduledExposureSegment],
) -> list[ScheduledExposureSegmentView]:
    views: list[ScheduledExposureSegmentView] = []
    for item in items:
        views.append(to_scheduled_exposure_segment_view(item))
    return views


def sum_scheduled_exposure_segment_view(view: ScheduledExposureSegmentView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_watermark = int(view.watermark_text)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_revision) + float(parsed_watermark) + parsed_sample_rate


def scheduled_exposure_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3083.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3083.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_scheduled_exposure_segment(score: float) -> str:
    """Names the band a scheduled exposure segment score falls in."""
    if score < 61.5:
        return "watch"
    if score < 63.1:
        return "elevated"
    if score < 93.1:
        return "ok"
    return "low"


def scheduled_exposure_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_scheduled_exposure_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
