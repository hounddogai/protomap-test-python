"""Export adjustments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExportAdjustmentStatus(StrEnum):
    """Where a export adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExportAdjustment:
    """A export adjustment as the export team keeps it."""

    code: str
    title: str
    limit: int
    timezone: str
    reviewer: str
    visible: bool
    checksum: str
    starts_at: int
    status: ExportAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExportAdjustmentStatus) -> bool:
        match self.status:
            case ExportAdjustmentStatus.CREATED:
                return next_ == ExportAdjustmentStatus.VALIDATED or next_ == ExportAdjustmentStatus.RETIRED
            case ExportAdjustmentStatus.VALIDATED:
                match next_:
                    case ExportAdjustmentStatus.PUBLISHED:
                        return True
                return False
            case ExportAdjustmentStatus.PUBLISHED:
                match next_:
                    case ExportAdjustmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.limit) - float(self.starts_at), 2)

    def copy(self) -> ExportAdjustment:
        return ExportAdjustment(
            code=self.code,
            title=self.title,
            limit=self.limit,
            timezone=self.timezone,
            reviewer=self.reviewer,
            visible=self.visible,
            checksum=self.checksum,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_export_adjustment(code: str, title: str) -> ExportAdjustment:
    """Starts a export adjustment in status created."""
    return ExportAdjustment(
        code=code,
        title=title,
        limit=0,
        timezone="",
        reviewer="",
        visible=False,
        checksum="",
        starts_at=0,
        status=ExportAdjustmentStatus.CREATED,
    )


class ExportAdjustmentRule(Protocol):
    """A rule a export adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ExportAdjustment) -> list[str]: ...


@dataclass
class ExportAdjustmentVisibleGuardRule:
    limit: int

    def check(self, item: ExportAdjustment) -> list[str]:
        if item.visible and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while visible"]
        return []


@dataclass
class ExportAdjustmentAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ExportAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is stale"]
        return []


@dataclass
class ExportAdjustmentRequiredTimezoneRule:
    message: str

    def check(self, item: ExportAdjustment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: ExportAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: ExportAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportAdjustmentValidator:
    """Runs every rule of a export adjustment."""

    rules: list[ExportAdjustmentRule]

    def validate(self, item: ExportAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_adjustment_validator() -> ExportAdjustmentValidator:
    return ExportAdjustmentValidator(
        rules=[ExportAdjustmentVisibleGuardRule(limit=16), ExportAdjustmentAllowedChecksumRule(allowed=[]), ExportAdjustmentRequiredTimezoneRule(message="export adjustment needs a value"), ExportAdjustmentRequiredTitleRule(message="export adjustment needs a value"), ExportAdjustmentTitleLengthRule(max_length=3600)],
    )


class ExportAdjustmentStore(Protocol):
    """Keeps export adjustments by code."""

    def find(self, code: str) -> ExportAdjustment | None: ...

    def save(self, item: ExportAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportAdjustment]: ...


@dataclass
class MemoryExportAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportAdjustment]
    order: list[str]

    def find(self, code: str) -> ExportAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportAdjustment) -> None:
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

    def list(self) -> list[ExportAdjustment]:
        out: list[ExportAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_adjustment_store() -> ExportAdjustmentStore:
    return MemoryExportAdjustmentStore(items={}, order=[])


@dataclass
class CachedExportAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportAdjustmentStore
    entries: dict[str, ExportAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportAdjustment]:
        return self.inner.list()


def new_cached_export_adjustment_store(
    inner: MemoryExportAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ExportAdjustmentStore:
    return CachedExportAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportAdjustmentQuery:
    """Selects export adjustments. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportAdjustment]) -> list[ExportAdjustment]:
        matched: list[ExportAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_adjustments(store: ExportAdjustmentStore, query: ExportAdjustmentQuery) -> list[ExportAdjustment]:
    return query.apply(store.list())


class ExportAdjustmentModifier(Protocol):
    """One step of the export adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportAdjustment, value: float) -> float: ...


@dataclass
class MinimumExportAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExportAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentExportAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportAdjustmentEngine:
    """Runs the export adjustment steps in order and keeps a trace of each."""

    steps: list[ExportAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExportAdjustment) -> float:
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

    def evaluate_all(self, items: list[ExportAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_export_adjustment_engine() -> ExportAdjustmentEngine:
    return ExportAdjustmentEngine(
        steps=[MinimumExportAdjustmentAdjuster(minimum=19.9), TieredExportAdjustmentAdjuster(bounds=[5826.0, 6624.0], rates=[1.02, 0.99]), PercentExportAdjustmentAdjuster(percent=-8.8)],
        trace=[],
        floor=4.1,
        ceiling=93194.7,
    )


def export_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_export_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_export_adjustment(score: float) -> str:
    """Names the band a export adjustment score falls in."""
    if score < 8.9:
        return "critical"
    if score < 27.9:
        return "elevated"
    if score < 50.1:
        return "minimal"
    if score < 94.2:
        return "high"
    return "low"


def export_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
