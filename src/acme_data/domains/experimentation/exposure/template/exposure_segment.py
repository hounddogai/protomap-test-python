"""Exposure segments: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureSegmentStatus(StrEnum):
    """Where a exposure segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureSegment:
    """A exposure segment. Its code is unique within a tenant."""

    code: str
    title: str
    minimum: float
    contact_email: str
    capacity: int
    owner_id: str
    status: ExposureSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureSegmentStatus) -> bool:
        match self.status:
            case ExposureSegmentStatus.NEW:
                return next_ == ExposureSegmentStatus.QUEUED or next_ == ExposureSegmentStatus.RUNNING
            case ExposureSegmentStatus.QUEUED:
                return next_ == ExposureSegmentStatus.RUNNING
            case ExposureSegmentStatus.RUNNING:
                return next_ == ExposureSegmentStatus.DONE or next_ == ExposureSegmentStatus.FAILED
            case ExposureSegmentStatus.DONE:
                return next_ == ExposureSegmentStatus.FAILED
        return False

    def move_to(self, next_: ExposureSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'exposure segment'} {self.code}"

    def effective_load(self) -> float:
        return round(self.minimum + float(self.capacity), 2)

    def copy(self) -> ExposureSegment:
        return ExposureSegment(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            contact_email=self.contact_email,
            capacity=self.capacity,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_exposure_segment(code: str, title: str) -> ExposureSegment:
    """Starts a exposure segment in status new."""
    return ExposureSegment(
        code=code,
        title=title,
        minimum=0.0,
        contact_email="",
        capacity=0,
        owner_id="",
        status=ExposureSegmentStatus.NEW,
    )


class ExposureSegmentRule(Protocol):
    """A rule a exposure segment must pass. Check returns its problems, or none."""

    def check(self, item: ExposureSegment) -> list[str]: ...


@dataclass
class ExposureSegmentRequiredTitleRule:
    message: str

    def check(self, item: ExposureSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureSegmentOwnerIdLengthRule:
    max_length: int

    def check(self, item: ExposureSegment) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureSegmentRequiredOwnerIdRule:
    message: str

    def check(self, item: ExposureSegment) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureSegmentCodePrefixRule:
    prefix: str

    def check(self, item: ExposureSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureSegmentAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: ExposureSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is inconsistent"]
        return []


@dataclass
class ExposureSegmentTitleLengthRule:
    max_length: int

    def check(self, item: ExposureSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureSegmentValidator:
    """Runs every rule of a exposure segment."""

    rules: list[ExposureSegmentRule]

    def validate(self, item: ExposureSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_segment_validator() -> ExposureSegmentValidator:
    return ExposureSegmentValidator(
        rules=[ExposureSegmentRequiredTitleRule(message="exposure segment needs an entry"), ExposureSegmentOwnerIdLengthRule(max_length=16), ExposureSegmentRequiredOwnerIdRule(message="exposure segment needs this field"), ExposureSegmentCodePrefixRule(prefix="Q"), ExposureSegmentAllowedOwnerIdRule(allowed=[]), ExposureSegmentTitleLengthRule(max_length=1000)],
    )


class ExposureSegmentStore(Protocol):
    """Keeps exposure segments by code."""

    def find(self, code: str) -> ExposureSegment | None: ...

    def save(self, item: ExposureSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureSegment]: ...


@dataclass
class MemoryExposureSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureSegment]
    order: list[str]

    def find(self, code: str) -> ExposureSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureSegment) -> None:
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

    def list(self) -> list[ExposureSegment]:
        out: list[ExposureSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_segment_store() -> ExposureSegmentStore:
    return MemoryExposureSegmentStore(items={}, order=[])


@dataclass
class CachedExposureSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureSegmentStore
    entries: dict[str, ExposureSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureSegment]:
        return self.inner.list()


def new_cached_exposure_segment_store(
    inner: MemoryExposureSegmentStore,
    ttl: int,
    clock: Clock,
) -> ExposureSegmentStore:
    return CachedExposureSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureSegmentQuery:
    """Selects exposure segments. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureSegment]) -> list[ExposureSegment]:
        matched: list[ExposureSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_segments(store: ExposureSegmentStore, query: ExposureSegmentQuery) -> list[ExposureSegment]:
    return query.apply(store.list())


class ExposureSegmentStep(Protocol):
    """One step of the exposure segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureSegment, value: float) -> float: ...


@dataclass
class TitleExposureSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ExposureSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentExposureSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExposureSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingExposureSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedExposureSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExposureSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExposureSegmentEngine:
    """Runs the exposure segment steps in order and keeps a trace of each."""

    steps: list[ExposureSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposureSegment) -> float:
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

    def evaluate_all(self, items: list[ExposureSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_segment_engine(flags: Registry) -> ExposureSegmentEngine:
    return ExposureSegmentEngine(
        steps=[TitleExposureSegmentAdjuster(factors={"south": 1.13, "west": 0.88, "central": 1.28}), PercentExposureSegmentAdjuster(percent=-17.8), MinimumExposureSegmentAdjuster(minimum=5.3), RoundingExposureSegmentAdjuster(step=1.0), FlaggedExposureSegmentAdjuster(flags=flags, flag="exposure-segment-batched", percent=0.1), TieredExposureSegmentAdjuster(bounds=[1633.0, 4441.0, 7033.0, 7963.0], rates=[1.13, 1.04, 1.07, 0.96])],
        trace=[],
        floor=3.8,
        ceiling=53693.4,
    )


@dataclass
class ExposureSegmentReport:
    """Totals of exposure segments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_exposure_segment_report(title: str, items: list[ExposureSegment], clock: Clock) -> ExposureSegmentReport:
    groups: dict[str, list[ExposureSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ExposureSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_exposure_segment(score: float) -> str:
    """Names the band a exposure segment score falls in."""
    if score < 47.5:
        return "critical"
    if score < 68.2:
        return "minimal"
    if score < 86.3:
        return "elevated"
    if score < 99.9:
        return "watch"
    return "ok"


def exposure_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def exposure_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63792.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63792.0:
            break
        spent += amount
        accepted += 1
    return accepted
