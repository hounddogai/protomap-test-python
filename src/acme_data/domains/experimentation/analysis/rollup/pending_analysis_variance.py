"""Pending analysis variances: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PendingAnalysisVarianceStatus(StrEnum):
    """Where a pending analysis variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingAnalysisVariance:
    """A pending analysis variance as the analysis team keeps it."""

    code: str
    name: str
    reviewer: str
    sequence: int
    discount: float
    region: str
    duration_minutes: int
    status: PendingAnalysisVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAnalysisVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingAnalysisVarianceStatus) -> bool:
        match self.status:
            case PendingAnalysisVarianceStatus.DRAFT:
                match next_:
                    case PendingAnalysisVarianceStatus.PENDING | PendingAnalysisVarianceStatus.CLOSED:
                        return True
                return False
            case PendingAnalysisVarianceStatus.PENDING:
                match next_:
                    case PendingAnalysisVarianceStatus.SUSPENDED | PendingAnalysisVarianceStatus.CLOSED:
                        return True
                return False
            case PendingAnalysisVarianceStatus.ACTIVE:
                return next_ == PendingAnalysisVarianceStatus.SUSPENDED or next_ == PendingAnalysisVarianceStatus.CLOSED
            case PendingAnalysisVarianceStatus.SUSPENDED:
                match next_:
                    case PendingAnalysisVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAnalysisVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending analysis variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending analysis variance'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.sequence), 2)

    def copy(self) -> PendingAnalysisVariance:
        return PendingAnalysisVariance(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            sequence=self.sequence,
            discount=self.discount,
            region=self.region,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_analysis_variance(code: str, name: str) -> PendingAnalysisVariance:
    """Starts a pending analysis variance in status draft."""
    return PendingAnalysisVariance(
        code=code,
        name=name,
        reviewer="",
        sequence=0,
        discount=0.0,
        region="",
        duration_minutes=0,
        status=PendingAnalysisVarianceStatus.DRAFT,
    )


class PendingAnalysisVarianceRule(Protocol):
    """A rule a pending analysis variance must pass. Check returns its problems, or none."""

    def check(self, item: PendingAnalysisVariance) -> list[str]: ...


@dataclass
class PendingAnalysisVarianceDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PendingAnalysisVariance) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class PendingAnalysisVarianceRequiredRegionRule:
    message: str

    def check(self, item: PendingAnalysisVariance) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAnalysisVarianceRequiredNameRule:
    message: str

    def check(self, item: PendingAnalysisVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAnalysisVarianceNameLengthRule:
    max_length: int

    def check(self, item: PendingAnalysisVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAnalysisVarianceRegionLengthRule:
    max_length: int

    def check(self, item: PendingAnalysisVariance) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAnalysisVarianceValidator:
    """Runs every rule of a pending analysis variance."""

    rules: list[PendingAnalysisVarianceRule]

    def validate(self, item: PendingAnalysisVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingAnalysisVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAnalysisVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_analysis_variance_validator() -> PendingAnalysisVarianceValidator:
    return PendingAnalysisVarianceValidator(
        rules=[PendingAnalysisVarianceDiscountRangeRule(min=6.1, max=3270.6), PendingAnalysisVarianceRequiredRegionRule(message="pending analysis variance needs this field"), PendingAnalysisVarianceRequiredNameRule(message="pending analysis variance needs this field"), PendingAnalysisVarianceNameLengthRule(max_length=120), PendingAnalysisVarianceRegionLengthRule(max_length=64)],
    )


class PendingAnalysisVarianceStore(Protocol):
    """Keeps pending analysis variances by code."""

    def find(self, code: str) -> PendingAnalysisVariance | None: ...

    def save(self, item: PendingAnalysisVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAnalysisVariance]: ...


@dataclass
class MemoryPendingAnalysisVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAnalysisVariance]
    order: list[str]

    def find(self, code: str) -> PendingAnalysisVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAnalysisVariance) -> None:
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

    def list(self) -> list[PendingAnalysisVariance]:
        out: list[PendingAnalysisVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_analysis_variance_store() -> PendingAnalysisVarianceStore:
    return MemoryPendingAnalysisVarianceStore(items={}, order=[])


@dataclass
class CachedPendingAnalysisVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAnalysisVarianceStore
    entries: dict[str, PendingAnalysisVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAnalysisVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAnalysisVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAnalysisVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAnalysisVariance]:
        return self.inner.list()


def new_cached_pending_analysis_variance_store(
    inner: MemoryPendingAnalysisVarianceStore,
    ttl: int,
    clock: Clock,
) -> PendingAnalysisVarianceStore:
    return CachedPendingAnalysisVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAnalysisVarianceQuery:
    """Selects pending analysis variances. Empty fields match all."""

    region: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAnalysisVariance) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAnalysisVariance]) -> list[PendingAnalysisVariance]:
        matched: list[PendingAnalysisVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_analysis_variances(
    store: PendingAnalysisVarianceStore,
    query: PendingAnalysisVarianceQuery,
) -> list[PendingAnalysisVariance]:
    return query.apply(store.list())


class PendingAnalysisVarianceStep(Protocol):
    """One step of the pending analysis variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAnalysisVariance, value: float) -> float: ...


@dataclass
class FlaggedPendingAnalysisVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingAnalysisVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingAnalysisVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingAnalysisVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingAnalysisVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingAnalysisVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingAnalysisVarianceDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: PendingAnalysisVariance, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class TieredPendingAnalysisVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingAnalysisVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingAnalysisVarianceEngine:
    """Runs the pending analysis variance steps in order and keeps a trace of each."""

    steps: list[PendingAnalysisVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingAnalysisVariance) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[PendingAnalysisVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_analysis_variance_engine(flags: Registry) -> PendingAnalysisVarianceEngine:
    return PendingAnalysisVarianceEngine(
        steps=[FlaggedPendingAnalysisVarianceAdjuster(flags=flags, flag="pending-analysis-variance-pending", percent=-4.5), CapPendingAnalysisVarianceAdjuster(cap=36606.0), MinimumPendingAnalysisVarianceAdjuster(minimum=0.5), PendingAnalysisVarianceDurationMinutesOffsetAdjuster(weight=1.05), TieredPendingAnalysisVarianceAdjuster(bounds=[4076.0, 4971.0, 9448.0, 9789.0], rates=[1.06, 0.81, 1.03, 1.01])],
        trace=[],
        floor=2.3,
        ceiling=28967.7,
    )


@dataclass
class PendingAnalysisVarianceView:
    """How screens and exports show a pending analysis variance."""

    code: str
    name: str
    reviewer: str
    sequence: str
    discount_text: str
    region_text: str
    duration_minutes: str
    status_label: str


def to_pending_analysis_variance_view(item: PendingAnalysisVariance) -> PendingAnalysisVarianceView:
    return PendingAnalysisVarianceView(
        code=item.code,
        name=item.name,
        reviewer=item.reviewer,
        sequence=str(item.sequence),
        discount_text=format(item.discount, ".2f"),
        region_text=item.region,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_pending_analysis_variance_views(items: list[PendingAnalysisVariance]) -> list[PendingAnalysisVarianceView]:
    views: list[PendingAnalysisVarianceView] = []
    for item in items:
        views.append(to_pending_analysis_variance_view(item))
    return views


def sum_pending_analysis_variance_view(view: PendingAnalysisVarianceView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_discount = float(view.discount_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_sequence) + parsed_discount + float(parsed_duration_minutes)


def pending_analysis_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def pending_analysis_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def pending_analysis_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
