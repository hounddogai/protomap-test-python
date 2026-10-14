"""Exposure estimates: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ExposureEstimateStatus(StrEnum):
    """Where a exposure estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExposureEstimate:
    """The record of a exposure estimate and its current status."""

    code: str
    name: str
    country: str
    summary: str
    margin: float
    owner_id: str
    duration_minutes: int
    limit: int
    starts_at: int
    schema_version: int
    grace_days: int
    status: ExposureEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExposureEstimateStatus) -> bool:
        match self.status:
            case ExposureEstimateStatus.DRAFT:
                match next_:
                    case ExposureEstimateStatus.PENDING:
                        return True
                return False
            case ExposureEstimateStatus.PENDING:
                match next_:
                    case ExposureEstimateStatus.ACTIVE | ExposureEstimateStatus.SUSPENDED:
                        return True
                return False
            case ExposureEstimateStatus.ACTIVE:
                match next_:
                    case ExposureEstimateStatus.CLOSED:
                        return True
                return False
            case ExposureEstimateStatus.SUSPENDED:
                match next_:
                    case ExposureEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.schema_version) * float(self.grace_days), 2)

    def copy(self) -> ExposureEstimate:
        return ExposureEstimate(
            code=self.code,
            name=self.name,
            country=self.country,
            summary=self.summary,
            margin=self.margin,
            owner_id=self.owner_id,
            duration_minutes=self.duration_minutes,
            limit=self.limit,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_exposure_estimate(code: str, name: str) -> ExposureEstimate:
    """Starts a exposure estimate in status draft."""
    return ExposureEstimate(
        code=code,
        name=name,
        country="",
        summary="",
        margin=0.0,
        owner_id="",
        duration_minutes=0,
        limit=0,
        starts_at=0,
        schema_version=0,
        grace_days=0,
        status=ExposureEstimateStatus.DRAFT,
    )


class ExposureEstimateRule(Protocol):
    """A rule a exposure estimate must pass. Check returns its problems, or none."""

    def check(self, item: ExposureEstimate) -> list[str]: ...


@dataclass
class ExposureEstimateRequiredCountryRule:
    message: str

    def check(self, item: ExposureEstimate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ExposureEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureEstimateCodeLengthRule:
    max_length: int

    def check(self, item: ExposureEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureEstimateStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExposureEstimate) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureEstimateValidator:
    """Runs every rule of a exposure estimate."""

    rules: list[ExposureEstimateRule]

    def validate(self, item: ExposureEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_estimate_validator() -> ExposureEstimateValidator:
    return ExposureEstimateValidator(
        rules=[ExposureEstimateRequiredCountryRule(message="exposure estimate needs an entry"), ExposureEstimateCodePrefixRule(prefix="X"), ExposureEstimateCodeLengthRule(max_length=32), ExposureEstimateStartsAtRangeRule(min=64, max=255)],
    )


class ExposureEstimateStore(Protocol):
    """Keeps exposure estimates by code."""

    def find(self, code: str) -> ExposureEstimate | None: ...

    def save(self, item: ExposureEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureEstimate]: ...


@dataclass
class MemoryExposureEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureEstimate]
    order: list[str]

    def find(self, code: str) -> ExposureEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureEstimate) -> None:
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

    def list(self) -> list[ExposureEstimate]:
        out: list[ExposureEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_estimate_store() -> ExposureEstimateStore:
    return MemoryExposureEstimateStore(items={}, order=[])


@dataclass
class CachedExposureEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureEstimateStore
    entries: dict[str, ExposureEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureEstimate]:
        return self.inner.list()


def new_cached_exposure_estimate_store(
    inner: MemoryExposureEstimateStore,
    ttl: int,
    clock: Clock,
) -> ExposureEstimateStore:
    return CachedExposureEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureEstimateQuery:
    """Selects exposure estimates. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureEstimate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureEstimate]) -> list[ExposureEstimate]:
        matched: list[ExposureEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_estimates(store: ExposureEstimateStore, query: ExposureEstimateQuery) -> list[ExposureEstimate]:
    return query.apply(store.list())


class ExposureEstimateStep(Protocol):
    """One step of the exposure estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureEstimate, value: float) -> float: ...


@dataclass
class TieredExposureEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExposureEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryExposureEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ExposureEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentExposureEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedExposureEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExposureEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExposureEstimateEngine:
    """Runs the exposure estimate steps in order and keeps a trace of each."""

    steps: list[ExposureEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExposureEstimate) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ExposureEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_exposure_estimate_engine(flags: Registry) -> ExposureEstimateEngine:
    return ExposureEstimateEngine(
        steps=[TieredExposureEstimateAdjuster(bounds=[4929.0, 6451.0, 7248.0, 8636.0], rates=[0.94, 1.07, 0.91, 0.98]), MinimumExposureEstimateAdjuster(minimum=21.4), CountryExposureEstimateAdjuster(factors={"west": 1.16}), PercentExposureEstimateAdjuster(percent=-20.1), FlaggedExposureEstimateAdjuster(flags=flags, flag="exposure-estimate-weighted", percent=3.2), CapExposureEstimateAdjuster(cap=3357.0)],
        trace=[],
        floor=3.1,
        ceiling=55556.3,
    )


@dataclass
class ExposureEstimateView:
    """How screens and exports show a exposure estimate."""

    code_text: str
    name: str
    country_text: str
    summary_text: str
    margin: str
    owner_id: str
    duration_minutes_text: str
    limit: str
    starts_at: str
    schema_version_text: str
    grace_days_text: str
    status_label: str


def to_exposure_estimate_view(item: ExposureEstimate) -> ExposureEstimateView:
    return ExposureEstimateView(
        code_text=item.code,
        name=truncate(item.name, 64),
        country_text=truncate(item.country, 120),
        summary_text=item.summary,
        margin=format(item.margin, ".2f"),
        owner_id=item.owner_id,
        duration_minutes_text=str(item.duration_minutes),
        limit=str(item.limit),
        starts_at=str(item.starts_at),
        schema_version_text=str(item.schema_version),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_estimate_views(items: list[ExposureEstimate]) -> list[ExposureEstimateView]:
    views: list[ExposureEstimateView] = []
    for item in items:
        views.append(to_exposure_estimate_view(item))
    return views


def sum_exposure_estimate_view(view: ExposureEstimateView) -> float:
    parsed_margin = float(view.margin)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_limit = int(view.limit)
    return parsed_margin + float(parsed_duration_minutes) + float(parsed_limit)


def exposure_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_exposure_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_exposure_estimate(score: float) -> str:
    """Names the band a exposure estimate score falls in."""
    if score < 4.3:
        return "minimal"
    if score < 54.3:
        return "critical"
    if score < 75.6:
        return "medium"
    return "elevated"
