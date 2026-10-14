"""Adaptive cache entry metrics: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveCacheEntryMetricStatus(StrEnum):
    """Where a adaptive cache entry metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveCacheEntryMetric:
    """The record of a adaptive cache entry metric and its current status."""

    code: str
    label: str
    threshold: float
    checksum: str
    country: str
    floor_value: float
    schema_version: int
    updated_at: int
    sequence: int
    status: AdaptiveCacheEntryMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCacheEntryMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCacheEntryMetricStatus) -> bool:
        match self.status:
            case AdaptiveCacheEntryMetricStatus.OPEN:
                return next_ == AdaptiveCacheEntryMetricStatus.REOPENED
            case AdaptiveCacheEntryMetricStatus.IN_REVIEW:
                match next_:
                    case AdaptiveCacheEntryMetricStatus.REOPENED:
                        return True
                return False
            case AdaptiveCacheEntryMetricStatus.RESOLVED:
                match next_:
                    case AdaptiveCacheEntryMetricStatus.REOPENED:
                        return True
                return False
            case AdaptiveCacheEntryMetricStatus.REOPENED:
                match next_:
                    case AdaptiveCacheEntryMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveCacheEntryMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive cache entry metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'adaptive cache entry metric'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.schema_version) * self.floor_value, 2)

    def copy(self) -> AdaptiveCacheEntryMetric:
        return AdaptiveCacheEntryMetric(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            checksum=self.checksum,
            country=self.country,
            floor_value=self.floor_value,
            schema_version=self.schema_version,
            updated_at=self.updated_at,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_cache_entry_metric(code: str, label: str) -> AdaptiveCacheEntryMetric:
    """Starts a adaptive cache entry metric in status open."""
    return AdaptiveCacheEntryMetric(
        code=code,
        label=label,
        threshold=0.0,
        checksum="",
        country="",
        floor_value=0.0,
        schema_version=0,
        updated_at=0,
        sequence=0,
        status=AdaptiveCacheEntryMetricStatus.OPEN,
    )


class AdaptiveCacheEntryMetricRule(Protocol):
    """A rule a adaptive cache entry metric must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCacheEntryMetric) -> list[str]: ...


@dataclass
class AdaptiveCacheEntryMetricRequiredCountryRule:
    message: str

    def check(self, item: AdaptiveCacheEntryMetric) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCacheEntryMetricRequiredChecksumRule:
    message: str

    def check(self, item: AdaptiveCacheEntryMetric) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCacheEntryMetricChecksumLengthRule:
    max_length: int

    def check(self, item: AdaptiveCacheEntryMetric) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCacheEntryMetricUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCacheEntryMetric) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCacheEntryMetricValidator:
    """Runs every rule of a adaptive cache entry metric."""

    rules: list[AdaptiveCacheEntryMetricRule]

    def validate(self, item: AdaptiveCacheEntryMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveCacheEntryMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCacheEntryMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_cache_entry_metric_validator() -> AdaptiveCacheEntryMetricValidator:
    return AdaptiveCacheEntryMetricValidator(
        rules=[AdaptiveCacheEntryMetricRequiredCountryRule(message="adaptive cache entry metric needs this field"), AdaptiveCacheEntryMetricRequiredChecksumRule(message="adaptive cache entry metric needs a value"), AdaptiveCacheEntryMetricChecksumLengthRule(max_length=86400), AdaptiveCacheEntryMetricUpdatedAtRangeRule(min=64, max=255)],
    )


class AdaptiveCacheEntryMetricStore(Protocol):
    """Keeps adaptive cache entry metrics by code."""

    def find(self, code: str) -> AdaptiveCacheEntryMetric | None: ...

    def save(self, item: AdaptiveCacheEntryMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCacheEntryMetric]: ...


@dataclass
class MemoryAdaptiveCacheEntryMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCacheEntryMetric]
    order: list[str]

    def find(self, code: str) -> AdaptiveCacheEntryMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCacheEntryMetric) -> None:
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

    def list(self) -> list[AdaptiveCacheEntryMetric]:
        out: list[AdaptiveCacheEntryMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_cache_entry_metric_store() -> AdaptiveCacheEntryMetricStore:
    return MemoryAdaptiveCacheEntryMetricStore(items={}, order=[])


@dataclass
class CachedAdaptiveCacheEntryMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCacheEntryMetricStore
    entries: dict[str, AdaptiveCacheEntryMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCacheEntryMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCacheEntryMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCacheEntryMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCacheEntryMetric]:
        return self.inner.list()


def new_cached_adaptive_cache_entry_metric_store(
    inner: MemoryAdaptiveCacheEntryMetricStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCacheEntryMetricStore:
    return CachedAdaptiveCacheEntryMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCacheEntryMetricQuery:
    """Selects adaptive cache entry metrics. Empty fields match all."""

    country: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCacheEntryMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCacheEntryMetric]) -> list[AdaptiveCacheEntryMetric]:
        matched: list[AdaptiveCacheEntryMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_cache_entry_metrics(
    store: AdaptiveCacheEntryMetricStore,
    query: AdaptiveCacheEntryMetricQuery,
) -> list[AdaptiveCacheEntryMetric]:
    return query.apply(store.list())


class AdaptiveCacheEntryMetricStep(Protocol):
    """One step of the adaptive cache entry metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCacheEntryMetric, value: float) -> float: ...


@dataclass
class TieredAdaptiveCacheEntryMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveCacheEntryMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryAdaptiveCacheEntryMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: AdaptiveCacheEntryMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveCacheEntryMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveCacheEntryMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveCacheEntryMetricEngine:
    """Runs the adaptive cache entry metric steps in order and keeps a trace of each."""

    steps: list[AdaptiveCacheEntryMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveCacheEntryMetric) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[AdaptiveCacheEntryMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_cache_entry_metric_engine() -> AdaptiveCacheEntryMetricEngine:
    return AdaptiveCacheEntryMetricEngine(
        steps=[TieredAdaptiveCacheEntryMetricAdjuster(bounds=[352.0, 6293.0, 9626.0], rates=[0.97, 1.03, 1.17]), CountryAdaptiveCacheEntryMetricAdjuster(factors={"online": 1.31}), RoundingAdaptiveCacheEntryMetricAdjuster(step=0.1)],
        trace=[],
        floor=2.1,
        ceiling=3782.2,
    )


@dataclass
class AdaptiveCacheEntryMetricView:
    """How screens and exports show a adaptive cache entry metric."""

    code: str
    label: str
    threshold_text: str
    checksum: str
    country: str
    floor_value: str
    schema_version: str
    updated_at: str
    sequence: str
    status_label: str


def to_adaptive_cache_entry_metric_view(item: AdaptiveCacheEntryMetric) -> AdaptiveCacheEntryMetricView:
    return AdaptiveCacheEntryMetricView(
        code=item.code,
        label=truncate(item.label, 40),
        threshold_text=format(item.threshold, ".2f"),
        checksum=truncate(item.checksum, 80),
        country=truncate(item.country, 80),
        floor_value=format(item.floor_value, ".2f"),
        schema_version=str(item.schema_version),
        updated_at=str(item.updated_at),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_cache_entry_metric_views(
    items: list[AdaptiveCacheEntryMetric],
) -> list[AdaptiveCacheEntryMetricView]:
    views: list[AdaptiveCacheEntryMetricView] = []
    for item in items:
        views.append(to_adaptive_cache_entry_metric_view(item))
    return views


def sum_adaptive_cache_entry_metric_view(view: AdaptiveCacheEntryMetricView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_floor_value = float(view.floor_value)
    parsed_schema_version = int(view.schema_version)
    return parsed_threshold + parsed_floor_value + float(parsed_schema_version)


@dataclass
class AdaptiveCacheEntryMetricReport:
    """Totals of adaptive cache entry metrics by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_adaptive_cache_entry_metric_report(
    title: str,
    items: list[AdaptiveCacheEntryMetric],
    clock: Clock,
) -> AdaptiveCacheEntryMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveCacheEntryMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveCacheEntryMetricDesk:
    """Moves adaptive cache entry metrics through their life cycle and keeps a journal of what it did."""

    store: AdaptiveCacheEntryMetricStore
    validator: AdaptiveCacheEntryMetricValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveCacheEntryMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cache entry metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveCacheEntryMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cache entry metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveCacheEntryMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cache entry metric {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_cache_entry_metric_desk(
    store: AdaptiveCacheEntryMetricStore,
    clock: Clock,
) -> AdaptiveCacheEntryMetricDesk:
    return AdaptiveCacheEntryMetricDesk(
        store=store,
        validator=default_adaptive_cache_entry_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_cache_entry_metric_engine(),
    )


def probe_adaptive_cache_entry_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-cache-entry-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_cache_entry_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_adaptive_cache_entry_metric(score: float) -> str:
    """Names the band a adaptive cache entry metric score falls in."""
    if score < 9.3:
        return "minimal"
    if score < 25.4:
        return "watch"
    if score < 49.0:
        return "medium"
    if score < 57.5:
        return "ok"
    return "critical"


def adaptive_cache_entry_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
