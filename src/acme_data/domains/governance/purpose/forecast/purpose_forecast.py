"""Purpose forecasts: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.estimate.access_request_estimate import (
    classify_access_request_estimate,
)
from acme_data.domains.governance.access_request.estimate.pending_access_request_variance import (
    PendingAccessRequestVariance,
)
from acme_data.domains.governance.consent.forecast.consent_audit import consent_audit_bucket
from acme_data.domains.governance.consent.forecast.regional_consent_forecast import RegionalConsentForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeForecastStatus(StrEnum):
    """Where a purpose forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PurposeForecast:
    """A purpose forecast. Its code is unique within a tenant."""

    code: str
    label: str
    title: str
    accuracy: float
    notes: str
    ceiling: float
    dataset_id: str
    status: PurposeForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeForecastStatus) -> bool:
        match self.status:
            case PurposeForecastStatus.REQUESTED:
                match next_:
                    case PurposeForecastStatus.REVOKED | PurposeForecastStatus.EXPIRED:
                        return True
                return False
            case PurposeForecastStatus.GRANTED:
                return next_ == PurposeForecastStatus.REVOKED or next_ == PurposeForecastStatus.EXPIRED
            case PurposeForecastStatus.REVOKED:
                return next_ == PurposeForecastStatus.EXPIRED
        return False

    def move_to(self, next_: PurposeForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(self.ceiling * self.accuracy, 2)

    def copy(self) -> PurposeForecast:
        return PurposeForecast(
            code=self.code,
            label=self.label,
            title=self.title,
            accuracy=self.accuracy,
            notes=self.notes,
            ceiling=self.ceiling,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_purpose_forecast(code: str, label: str) -> PurposeForecast:
    """Starts a purpose forecast in status requested."""
    return PurposeForecast(
        code=code,
        label=label,
        title="",
        accuracy=0.0,
        notes="",
        ceiling=0.0,
        dataset_id="",
        status=PurposeForecastStatus.REQUESTED,
    )


class PurposeForecastRule(Protocol):
    """A rule a purpose forecast must pass. Check returns its problems, or none."""

    def check(self, item: PurposeForecast) -> list[str]: ...


@dataclass
class PurposeForecastLabelLengthRule:
    max_length: int

    def check(self, item: PurposeForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeForecastCodeLengthRule:
    max_length: int

    def check(self, item: PurposeForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeForecastAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PurposeForecast) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class PurposeForecastRequiredLabelRule:
    message: str

    def check(self, item: PurposeForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeForecastRequiredNotesRule:
    message: str

    def check(self, item: PurposeForecast) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeForecastValidator:
    """Runs every rule of a purpose forecast."""

    rules: list[PurposeForecastRule]

    def validate(self, item: PurposeForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_forecast_validator() -> PurposeForecastValidator:
    return PurposeForecastValidator(
        rules=[PurposeForecastLabelLengthRule(max_length=1000), PurposeForecastCodeLengthRule(max_length=86400), PurposeForecastAccuracyRangeRule(min=6.0, max=2384.7), PurposeForecastRequiredLabelRule(message="purpose forecast needs an entry"), PurposeForecastRequiredNotesRule(message="purpose forecast needs an entry")],
    )


class PurposeForecastStore(Protocol):
    """Keeps purpose forecasts by code."""

    def find(self, code: str) -> PurposeForecast | None: ...

    def save(self, item: PurposeForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeForecast]: ...


@dataclass
class MemoryPurposeForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeForecast]
    order: list[str]

    def find(self, code: str) -> PurposeForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeForecast) -> None:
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

    def list(self) -> list[PurposeForecast]:
        out: list[PurposeForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_forecast_store() -> PurposeForecastStore:
    return MemoryPurposeForecastStore(items={}, order=[])


@dataclass
class CachedPurposeForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeForecastStore
    entries: dict[str, PurposeForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeForecast]:
        return self.inner.list()


def new_cached_purpose_forecast_store(
    inner: MemoryPurposeForecastStore,
    ttl: int,
    clock: Clock,
) -> PurposeForecastStore:
    return CachedPurposeForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeForecastQuery:
    """Selects purpose forecasts. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeForecast]) -> list[PurposeForecast]:
        matched: list[PurposeForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_forecasts(store: PurposeForecastStore, query: PurposeForecastQuery) -> list[PurposeForecast]:
    return query.apply(store.list())


class PurposeForecastFactor(Protocol):
    """One step of the purpose forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeForecast, value: float) -> float: ...


@dataclass
class TieredPurposeForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPurposeForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PurposeForecastAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: PurposeForecast, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class LabelPurposeForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PurposeForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPurposeForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PurposeForecastEngine:
    """Runs the purpose forecast steps in order and keeps a trace of each."""

    steps: list[PurposeForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeForecast) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_forecast_engine() -> PurposeForecastEngine:
    return PurposeForecastEngine(
        steps=[TieredPurposeForecastAdjuster(bounds=[356.0, 1522.0, 4259.0, 7263.0], rates=[1.19, 0.91, 1.11, 1.02]), MinimumPurposeForecastAdjuster(minimum=25.8), PurposeForecastAccuracyOffsetAdjuster(weight=1.56), LabelPurposeForecastAdjuster(factors={"retail": 1.28, "west": 1.38, "north": 1.08}), CapPurposeForecastAdjuster(cap=42357.0)],
        trace=[],
        floor=4.7,
        ceiling=75290.3,
    )


@dataclass
class PurposeForecastReport:
    """Totals of purpose forecasts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_purpose_forecast_report(title: str, items: list[PurposeForecast], clock: Clock) -> PurposeForecastReport:
    groups: dict[str, list[PurposeForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return PurposeForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def purpose_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_purpose_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_purpose_forecast(score: float) -> str:
    """Names the band a purpose forecast score falls in."""
    if score < 7.7:
        return "minimal"
    if score < 94.3:
        return "watch"
    return "critical"


def summarize_pending_access_request_variances_for_forecast(
    items: list[PendingAccessRequestVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_purpose_forecasts_from_variance(items: list[PendingAccessRequestVariance]) -> list[PurposeForecast]:
    out: list[PurposeForecast] = []
    for item in items:
        derived = new_purpose_forecast(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_purpose_forecast(item: PurposeForecast) -> str:
    return classify_access_request_estimate(item.adjusted_value())


def summarize_regional_consent_forecasts_for_forecast(items: list[RegionalConsentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_purpose_forecasts_from_forecast(items: list[RegionalConsentForecast]) -> list[PurposeForecast]:
    out: list[PurposeForecast] = []
    for item in items:
        derived = new_purpose_forecast(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def score_purpose_forecast(item: PurposeForecast) -> str:
    return consent_audit_bucket(item.adjusted_value())
