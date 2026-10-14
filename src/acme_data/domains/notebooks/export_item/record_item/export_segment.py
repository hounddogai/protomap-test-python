"""Export segments: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportSegmentStatus(StrEnum):
    """Where a export segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExportSegment:
    """One export segment, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    label: str
    description: str
    region: str
    floor_value: float
    expires_at: int
    status: ExportSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExportSegmentStatus) -> bool:
        match self.status:
            case ExportSegmentStatus.OPEN:
                match next_:
                    case ExportSegmentStatus.IN_REVIEW | ExportSegmentStatus.REOPENED:
                        return True
                return False
            case ExportSegmentStatus.IN_REVIEW:
                match next_:
                    case ExportSegmentStatus.REOPENED | ExportSegmentStatus.ARCHIVED:
                        return True
                return False
            case ExportSegmentStatus.RESOLVED:
                match next_:
                    case ExportSegmentStatus.REOPENED:
                        return True
                return False
            case ExportSegmentStatus.REOPENED:
                return next_ == ExportSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ExportSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_value(self) -> float:
        return round(self.floor_value - self.discount, 2)

    def copy(self) -> ExportSegment:
        return ExportSegment(
            code=self.code,
            name=self.name,
            discount=self.discount,
            label=self.label,
            description=self.description,
            region=self.region,
            floor_value=self.floor_value,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_export_segment(code: str, name: str) -> ExportSegment:
    """Starts a export segment in status open."""
    return ExportSegment(
        code=code,
        name=name,
        discount=0.0,
        label="",
        description="",
        region="",
        floor_value=0.0,
        expires_at=0,
        status=ExportSegmentStatus.OPEN,
    )


class ExportSegmentRule(Protocol):
    """A rule a export segment must pass. Check returns its problems, or none."""

    def check(self, item: ExportSegment) -> list[str]: ...


@dataclass
class ExportSegmentDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ExportSegment) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ExportSegmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ExportSegment) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportSegmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ExportSegment) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ExportSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ExportSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportSegmentValidator:
    """Runs every rule of a export segment."""

    rules: list[ExportSegmentRule]

    def validate(self, item: ExportSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_segment_validator() -> ExportSegmentValidator:
    return ExportSegmentValidator(
        rules=[ExportSegmentDiscountRangeRule(min=0.9, max=4717.3), ExportSegmentExpiresAtRangeRule(min=32, max=86400), ExportSegmentFloorValueRangeRule(min=3.5, max=1374.8), ExportSegmentCodeLengthRule(max_length=64)],
    )


class ExportSegmentStore(Protocol):
    """Keeps export segments by code."""

    def find(self, code: str) -> ExportSegment | None: ...

    def save(self, item: ExportSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportSegment]: ...


@dataclass
class MemoryExportSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportSegment]
    order: list[str]

    def find(self, code: str) -> ExportSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportSegment) -> None:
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

    def list(self) -> list[ExportSegment]:
        out: list[ExportSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_segment_store() -> ExportSegmentStore:
    return MemoryExportSegmentStore(items={}, order=[])


@dataclass
class CachedExportSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportSegmentStore
    entries: dict[str, ExportSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportSegment]:
        return self.inner.list()


def new_cached_export_segment_store(inner: MemoryExportSegmentStore, ttl: int, clock: Clock) -> ExportSegmentStore:
    return CachedExportSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportSegmentQuery:
    """Selects export segments. Empty fields match all."""

    region: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportSegment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportSegment]) -> list[ExportSegment]:
        matched: list[ExportSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_segments(store: ExportSegmentStore, query: ExportSegmentQuery) -> list[ExportSegment]:
    return query.apply(store.list())


class ExportSegmentFactor(Protocol):
    """One step of the export segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportSegment, value: float) -> float: ...


@dataclass
class FlaggedExportSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExportSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionExportSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ExportSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExportSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingExportSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExportSegmentEngine:
    """Runs the export segment steps in order and keeps a trace of each."""

    steps: list[ExportSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportSegment) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ExportSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_segment_engine(flags: Registry) -> ExportSegmentEngine:
    return ExportSegmentEngine(
        steps=[FlaggedExportSegmentAdjuster(flags=flags, flag="export-segment-capped", percent=-1.4), MinimumExportSegmentAdjuster(minimum=14.6), RegionExportSegmentAdjuster(factors={"north": 1.29}), TieredExportSegmentAdjuster(bounds=[4493.0, 6723.0], rates=[0.9, 0.84]), RoundingExportSegmentAdjuster(step=0.1)],
        trace=[],
        floor=3.7,
        ceiling=81977.0,
    )


@dataclass
class ExportSegmentView:
    """How screens and exports show a export segment."""

    code_text: str
    name: str
    discount: str
    label: str
    description_text: str
    region_text: str
    floor_value: str
    expires_at: str
    status_label: str


def to_export_segment_view(item: ExportSegment) -> ExportSegmentView:
    return ExportSegmentView(
        code_text=item.code,
        name=item.name,
        discount=format(item.discount, ".2f"),
        label=item.label,
        description_text=truncate(item.description, 120),
        region_text=truncate(item.region, 120),
        floor_value=format(item.floor_value, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_export_segment_views(items: list[ExportSegment]) -> list[ExportSegmentView]:
    views: list[ExportSegmentView] = []
    for item in items:
        views.append(to_export_segment_view(item))
    return views


def sum_export_segment_view(view: ExportSegmentView) -> float:
    parsed_discount = float(view.discount)
    parsed_floor_value = float(view.floor_value)
    parsed_expires_at = int(view.expires_at)
    return parsed_discount + parsed_floor_value + float(parsed_expires_at)


@dataclass
class ExportSegmentReport:
    """Totals of export segments by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_export_segment_report(title: str, items: list[ExportSegment], clock: Clock) -> ExportSegmentReport:
    groups: dict[str, list[ExportSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExportSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return ExportSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportSegmentCoordinator:
    """Moves export segments through their life cycle and keeps a journal of what it did."""

    store: ExportSegmentStore
    validator: ExportSegmentValidator
    clock: Clock
    journal: list[str]
    engine: ExportSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportSegmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportSegmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export segment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_export_segment_coordinator(
    store: ExportSegmentStore,
    clock: Clock,
    flags: Registry,
) -> ExportSegmentCoordinator:
    return ExportSegmentCoordinator(
        store=store,
        validator=default_export_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_export_segment_engine(flags),
    )


def export_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def export_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_export_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
