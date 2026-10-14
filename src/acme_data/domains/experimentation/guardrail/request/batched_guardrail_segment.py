"""Batched guardrail segments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedGuardrailSegmentStatus(StrEnum):
    """Where a batched guardrail segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedGuardrailSegment:
    """A batched guardrail segment. Its code is unique within a tenant."""

    code: str
    title: str
    region: str
    duration_minutes: int
    score: float
    column: str
    floor_value: float
    freshness_hours: int
    locale: str
    contact_email: str
    window_days: int
    status: BatchedGuardrailSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedGuardrailSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedGuardrailSegmentStatus) -> bool:
        match self.status:
            case BatchedGuardrailSegmentStatus.DRAFT:
                match next_:
                    case BatchedGuardrailSegmentStatus.ACTIVE | BatchedGuardrailSegmentStatus.CLOSED:
                        return True
                return False
            case BatchedGuardrailSegmentStatus.PENDING:
                return next_ == BatchedGuardrailSegmentStatus.SUSPENDED
            case BatchedGuardrailSegmentStatus.ACTIVE:
                return next_ == BatchedGuardrailSegmentStatus.SUSPENDED or next_ == BatchedGuardrailSegmentStatus.CLOSED
            case BatchedGuardrailSegmentStatus.SUSPENDED:
                match next_:
                    case BatchedGuardrailSegmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedGuardrailSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched guardrail segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) * self.floor_value, 2)

    def copy(self) -> BatchedGuardrailSegment:
        return BatchedGuardrailSegment(
            code=self.code,
            title=self.title,
            region=self.region,
            duration_minutes=self.duration_minutes,
            score=self.score,
            column=self.column,
            floor_value=self.floor_value,
            freshness_hours=self.freshness_hours,
            locale=self.locale,
            contact_email=self.contact_email,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_guardrail_segment(code: str, title: str) -> BatchedGuardrailSegment:
    """Starts a batched guardrail segment in status draft."""
    return BatchedGuardrailSegment(
        code=code,
        title=title,
        region="",
        duration_minutes=0,
        score=0.0,
        column="",
        floor_value=0.0,
        freshness_hours=0,
        locale="",
        contact_email="",
        window_days=0,
        status=BatchedGuardrailSegmentStatus.DRAFT,
    )


class BatchedGuardrailSegmentRule(Protocol):
    """A rule a batched guardrail segment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedGuardrailSegment) -> list[str]: ...


@dataclass
class BatchedGuardrailSegmentAllowedColumnRule:
    allowed: list[str]

    def check(self, item: BatchedGuardrailSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is too long"]
        return []


@dataclass
class BatchedGuardrailSegmentRequiredRegionRule:
    message: str

    def check(self, item: BatchedGuardrailSegment) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGuardrailSegmentFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: BatchedGuardrailSegment) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class BatchedGuardrailSegmentValidator:
    """Runs every rule of a batched guardrail segment."""

    rules: list[BatchedGuardrailSegmentRule]

    def validate(self, item: BatchedGuardrailSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedGuardrailSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedGuardrailSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_guardrail_segment_validator() -> BatchedGuardrailSegmentValidator:
    return BatchedGuardrailSegmentValidator(
        rules=[BatchedGuardrailSegmentAllowedColumnRule(allowed=["batched"]), BatchedGuardrailSegmentRequiredRegionRule(message="batched guardrail segment needs this field"), BatchedGuardrailSegmentFreshnessHoursRangeRule(min=255, max=86400)],
    )


class BatchedGuardrailSegmentStore(Protocol):
    """Keeps batched guardrail segments by code."""

    def find(self, code: str) -> BatchedGuardrailSegment | None: ...

    def save(self, item: BatchedGuardrailSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedGuardrailSegment]: ...


@dataclass
class MemoryBatchedGuardrailSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedGuardrailSegment]
    order: list[str]

    def find(self, code: str) -> BatchedGuardrailSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedGuardrailSegment) -> None:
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

    def list(self) -> list[BatchedGuardrailSegment]:
        out: list[BatchedGuardrailSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_guardrail_segment_store() -> BatchedGuardrailSegmentStore:
    return MemoryBatchedGuardrailSegmentStore(items={}, order=[])


@dataclass
class CachedBatchedGuardrailSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedGuardrailSegmentStore
    entries: dict[str, BatchedGuardrailSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedGuardrailSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedGuardrailSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedGuardrailSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedGuardrailSegment]:
        return self.inner.list()


def new_cached_batched_guardrail_segment_store(
    inner: MemoryBatchedGuardrailSegmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedGuardrailSegmentStore:
    return CachedBatchedGuardrailSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedGuardrailSegmentQuery:
    """Selects batched guardrail segments. Empty fields match all."""

    region: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedGuardrailSegment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedGuardrailSegment]) -> list[BatchedGuardrailSegment]:
        matched: list[BatchedGuardrailSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_guardrail_segments(
    store: BatchedGuardrailSegmentStore,
    query: BatchedGuardrailSegmentQuery,
) -> list[BatchedGuardrailSegment]:
    return query.apply(store.list())


class BatchedGuardrailSegmentStep(Protocol):
    """One step of the batched guardrail segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedGuardrailSegment, value: float) -> float: ...


@dataclass
class BatchedGuardrailSegmentScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: BatchedGuardrailSegment, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumBatchedGuardrailSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedGuardrailSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedGuardrailSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedGuardrailSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedGuardrailSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedGuardrailSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedGuardrailSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedGuardrailSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedGuardrailSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedGuardrailSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedGuardrailSegmentEngine:
    """Runs the batched guardrail segment steps in order and keeps a trace of each."""

    steps: list[BatchedGuardrailSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedGuardrailSegment) -> float:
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

    def evaluate_all(self, items: list[BatchedGuardrailSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_guardrail_segment_engine() -> BatchedGuardrailSegmentEngine:
    return BatchedGuardrailSegmentEngine(
        steps=[BatchedGuardrailSegmentScoreOffsetAdjuster(weight=0.97), MinimumBatchedGuardrailSegmentAdjuster(minimum=40.8), RoundingBatchedGuardrailSegmentAdjuster(step=0.5), PercentBatchedGuardrailSegmentAdjuster(percent=24.0), TieredBatchedGuardrailSegmentAdjuster(bounds=[3841.0, 6676.0], rates=[0.9, 1.01]), CapBatchedGuardrailSegmentAdjuster(cap=38800.0)],
        trace=[],
        floor=4.0,
        ceiling=69528.0,
    )


@dataclass
class BatchedGuardrailSegmentView:
    """How screens and exports show a batched guardrail segment."""

    code_text: str
    title_text: str
    region_text: str
    duration_minutes_text: str
    score: str
    column: str
    floor_value_text: str
    freshness_hours: str
    locale: str
    contact_email: str
    window_days_text: str
    status_label: str


def to_batched_guardrail_segment_view(item: BatchedGuardrailSegment) -> BatchedGuardrailSegmentView:
    return BatchedGuardrailSegmentView(
        code_text=item.code,
        title_text=item.title,
        region_text=item.region,
        duration_minutes_text=str(item.duration_minutes),
        score=format(item.score, ".2f"),
        column=item.column,
        floor_value_text=format(item.floor_value, ".2f"),
        freshness_hours=str(item.freshness_hours),
        locale=item.locale,
        contact_email=item.contact_email,
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_batched_guardrail_segment_views(items: list[BatchedGuardrailSegment]) -> list[BatchedGuardrailSegmentView]:
    views: list[BatchedGuardrailSegmentView] = []
    for item in items:
        views.append(to_batched_guardrail_segment_view(item))
    return views


def sum_batched_guardrail_segment_view(view: BatchedGuardrailSegmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_score = float(view.score)
    parsed_floor_value = float(view.floor_value_text)
    return float(parsed_duration_minutes) + parsed_score + parsed_floor_value


@dataclass
class BatchedGuardrailSegmentReport:
    """Totals of batched guardrail segments by region."""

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


def build_batched_guardrail_segment_report(
    title: str,
    items: list[BatchedGuardrailSegment],
    clock: Clock,
) -> BatchedGuardrailSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return BatchedGuardrailSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedGuardrailSegmentCoordinator:
    """Moves batched guardrail segments through their life cycle and keeps a journal of what it did."""

    store: BatchedGuardrailSegmentStore
    validator: BatchedGuardrailSegmentValidator
    clock: Clock
    journal: list[str]
    engine: BatchedGuardrailSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched guardrail segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedGuardrailSegmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched guardrail segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedGuardrailSegmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched guardrail segment {code} not found")
        result = self.engine.price(item)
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


def new_batched_guardrail_segment_coordinator(
    store: BatchedGuardrailSegmentStore,
    clock: Clock,
) -> BatchedGuardrailSegmentCoordinator:
    return BatchedGuardrailSegmentCoordinator(
        store=store,
        validator=default_batched_guardrail_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_guardrail_segment_engine(),
    )


def batched_guardrail_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_batched_guardrail_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-guardrail-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
