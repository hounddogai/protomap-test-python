"""Metric mappings: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.exposure_draft.exposure_tier import exposure_tier_weight
from acme_data.domains.experimentation.exposure.exposure_draft.weighted_exposure_draft import WeightedExposureDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricMappingStatus(StrEnum):
    """Where a metric mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MetricMapping:
    """A metric mapping. Its code is unique within a tenant."""

    code: str
    name: str
    notes: str
    feature_name: str
    sample_rate: float
    bytes_scanned: int
    attributes: dict[str, str]
    starts_at: int
    accuracy: float
    updated_at: int
    status: MetricMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MetricMappingStatus) -> bool:
        match self.status:
            case MetricMappingStatus.REQUESTED:
                return next_ == MetricMappingStatus.EXPIRED
            case MetricMappingStatus.GRANTED:
                return next_ == MetricMappingStatus.REVOKED
            case MetricMappingStatus.REVOKED:
                return next_ == MetricMappingStatus.EXPIRED
        return False

    def move_to(self, next_: MetricMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.accuracy * float(self.starts_at), 2)

    def copy(self) -> MetricMapping:
        return MetricMapping(
            code=self.code,
            name=self.name,
            notes=self.notes,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            attributes=self.attributes,
            starts_at=self.starts_at,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_metric_mapping(code: str, name: str) -> MetricMapping:
    """Starts a metric mapping in status requested."""
    return MetricMapping(
        code=code,
        name=name,
        notes="",
        feature_name="",
        sample_rate=0.0,
        bytes_scanned=0,
        attributes={},
        starts_at=0,
        accuracy=0.0,
        updated_at=0,
        status=MetricMappingStatus.REQUESTED,
    )


class MetricMappingRule(Protocol):
    """A rule a metric mapping must pass. Check returns its problems, or none."""

    def check(self, item: MetricMapping) -> list[str]: ...


@dataclass
class MetricMappingFeatureNameLengthRule:
    max_length: int

    def check(self, item: MetricMapping) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricMappingNameLengthRule:
    max_length: int

    def check(self, item: MetricMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricMappingRequiredNameRule:
    message: str

    def check(self, item: MetricMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricMappingStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: MetricMapping) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class MetricMappingAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: MetricMapping) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class MetricMappingCodePrefixRule:
    prefix: str

    def check(self, item: MetricMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricMappingValidator:
    """Runs every rule of a metric mapping."""

    rules: list[MetricMappingRule]

    def validate(self, item: MetricMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_mapping_validator() -> MetricMappingValidator:
    return MetricMappingValidator(
        rules=[MetricMappingFeatureNameLengthRule(max_length=86400), MetricMappingNameLengthRule(max_length=120), MetricMappingRequiredNameRule(message="metric mapping needs this field"), MetricMappingStartsAtRangeRule(min=3600, max=3600), MetricMappingAccuracyRangeRule(min=1.5, max=3589.8), MetricMappingCodePrefixRule(prefix="REF")],
    )


class MetricMappingStore(Protocol):
    """Keeps metric mappings by code."""

    def find(self, code: str) -> MetricMapping | None: ...

    def save(self, item: MetricMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricMapping]: ...


@dataclass
class MemoryMetricMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricMapping]
    order: list[str]

    def find(self, code: str) -> MetricMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricMapping) -> None:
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

    def list(self) -> list[MetricMapping]:
        out: list[MetricMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_mapping_store() -> MetricMappingStore:
    return MemoryMetricMappingStore(items={}, order=[])


@dataclass
class CachedMetricMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricMappingStore
    entries: dict[str, MetricMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricMapping]:
        return self.inner.list()


def new_cached_metric_mapping_store(inner: MemoryMetricMappingStore, ttl: int, clock: Clock) -> MetricMappingStore:
    return CachedMetricMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricMappingQuery:
    """Selects metric mappings. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricMapping]) -> list[MetricMapping]:
        matched: list[MetricMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_mappings(store: MetricMappingStore, query: MetricMappingQuery) -> list[MetricMapping]:
    return query.apply(store.list())


class MetricMappingFactor(Protocol):
    """One step of the metric mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricMapping, value: float) -> float: ...


@dataclass
class NameMetricMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MetricMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMetricMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumMetricMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMetricMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMetricMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MetricMappingEngine:
    """Runs the metric mapping steps in order and keeps a trace of each."""

    steps: list[MetricMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MetricMapping) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_metric_mapping_engine(flags: Registry) -> MetricMappingEngine:
    return MetricMappingEngine(
        steps=[NameMetricMappingAdjuster(factors={"north": 1.15}), TieredMetricMappingAdjuster(bounds=[1213.0, 8638.0], rates=[0.92, 0.84]), MinimumMetricMappingAdjuster(minimum=21.6), FlaggedMetricMappingAdjuster(flags=flags, flag="metric-mapping-primary", percent=2.3), RoundingMetricMappingAdjuster(step=5.0)],
        trace=[],
        floor=3.5,
        ceiling=73091.4,
    )


@dataclass
class MetricMappingView:
    """How screens and exports show a metric mapping."""

    code: str
    name: str
    notes: str
    feature_name_text: str
    sample_rate: str
    bytes_scanned_text: str
    starts_at: str
    accuracy: str
    updated_at: str
    status_label: str


def to_metric_mapping_view(item: MetricMapping) -> MetricMappingView:
    return MetricMappingView(
        code=item.code,
        name=truncate(item.name, 80),
        notes=item.notes,
        feature_name_text=item.feature_name,
        sample_rate=format(item.sample_rate, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        starts_at=str(item.starts_at),
        accuracy=format(item.accuracy, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_metric_mapping_views(items: list[MetricMapping]) -> list[MetricMappingView]:
    views: list[MetricMappingView] = []
    for item in items:
        views.append(to_metric_mapping_view(item))
    return views


def sum_metric_mapping_view(view: MetricMappingView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_sample_rate + float(parsed_bytes_scanned) + float(parsed_starts_at)


@dataclass
class MetricMappingReport:
    """Totals of metric mappings by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_metric_mapping_report(title: str, items: list[MetricMapping], clock: Clock) -> MetricMappingReport:
    groups: dict[str, list[MetricMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MetricMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return MetricMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MetricMappingManager:
    """Moves metric mappings through their life cycle and keeps a journal of what it did."""

    store: MetricMappingStore
    validator: MetricMappingValidator
    clock: Clock
    journal: list[str]
    engine: MetricMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricMappingStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricMappingStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_metric_mapping_manager(store: MetricMappingStore, clock: Clock, flags: Registry) -> MetricMappingManager:
    return MetricMappingManager(
        store=store,
        validator=default_metric_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_mapping_engine(flags),
    )


def probe_metric_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def metric_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def metric_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_metric_mapping_code(code: str) -> str:
    """Puts a metric mapping code in its canonical MM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MM-"):
        return clean
    return f"MM-{clean.replace(' ', '-')}"


def summarize_weighted_exposure_drafts_for_mapping(items: list[WeightedExposureDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_metric_mappings_from_draft(items: list[WeightedExposureDraft]) -> list[MetricMapping]:
    out: list[MetricMapping] = []
    for item in items:
        derived = new_metric_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_metric_mapping(item: MetricMapping) -> float:
    return exposure_tier_weight(9, True)
