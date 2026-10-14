"""Metric targets: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.manifests.analysis_manifest import classify_analysis_manifest
from acme_data.domains.experimentation.analysis.manifests.analysis_mapping import AnalysisMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class MetricTargetStatus(StrEnum):
    """Where a metric target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MetricTarget:
    """A metric target. Its code is unique within a tenant."""

    code: str
    name: str
    unit: str
    timezone: str
    sample_rate: float
    active: bool
    watermark: int
    cost: float
    dataset_id: str
    status: MetricTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MetricTargetStatus) -> bool:
        match self.status:
            case MetricTargetStatus.DRAFT:
                return next_ == MetricTargetStatus.PENDING or next_ == MetricTargetStatus.CLOSED
            case MetricTargetStatus.PENDING:
                match next_:
                    case MetricTargetStatus.ACTIVE | MetricTargetStatus.CLOSED:
                        return True
                return False
            case MetricTargetStatus.ACTIVE:
                match next_:
                    case MetricTargetStatus.SUSPENDED | MetricTargetStatus.CLOSED:
                        return True
                return False
            case MetricTargetStatus.SUSPENDED:
                match next_:
                    case MetricTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'metric target'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.sample_rate + float(self.watermark), 2)

    def copy(self) -> MetricTarget:
        return MetricTarget(
            code=self.code,
            name=self.name,
            unit=self.unit,
            timezone=self.timezone,
            sample_rate=self.sample_rate,
            active=self.active,
            watermark=self.watermark,
            cost=self.cost,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_metric_target(code: str, name: str) -> MetricTarget:
    """Starts a metric target in status draft."""
    return MetricTarget(
        code=code,
        name=name,
        unit="",
        timezone="",
        sample_rate=0.0,
        active=False,
        watermark=0,
        cost=0.0,
        dataset_id="",
        status=MetricTargetStatus.DRAFT,
    )


class MetricTargetRule(Protocol):
    """A rule a metric target must pass. Check returns its problems, or none."""

    def check(self, item: MetricTarget) -> list[str]: ...


@dataclass
class MetricTargetActiveGuardRule:
    limit: float

    def check(self, item: MetricTarget) -> list[str]:
        if item.active and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while active"]
        return []


@dataclass
class MetricTargetRequiredUnitRule:
    message: str

    def check(self, item: MetricTarget) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricTargetWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: MetricTarget) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricTargetAllowedNameRule:
    allowed: list[str]

    def check(self, item: MetricTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class MetricTargetTimezoneLengthRule:
    max_length: int

    def check(self, item: MetricTarget) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricTargetCostRangeRule:
    min: float
    max: float

    def check(self, item: MetricTarget) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricTargetValidator:
    """Runs every rule of a metric target."""

    rules: list[MetricTargetRule]

    def validate(self, item: MetricTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_target_validator() -> MetricTargetValidator:
    return MetricTargetValidator(
        rules=[MetricTargetActiveGuardRule(limit=6.2), MetricTargetRequiredUnitRule(message="metric target needs this field"), MetricTargetWatermarkRangeRule(min=3600, max=86400), MetricTargetAllowedNameRule(allowed=["legacy", "manual", "fallback"]), MetricTargetTimezoneLengthRule(max_length=3600), MetricTargetCostRangeRule(min=4.8, max=4708.2)],
    )


class MetricTargetStore(Protocol):
    """Keeps metric targets by code."""

    def find(self, code: str) -> MetricTarget | None: ...

    def save(self, item: MetricTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricTarget]: ...


@dataclass
class MemoryMetricTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricTarget]
    order: list[str]

    def find(self, code: str) -> MetricTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricTarget) -> None:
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

    def list(self) -> list[MetricTarget]:
        out: list[MetricTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_target_store() -> MetricTargetStore:
    return MemoryMetricTargetStore(items={}, order=[])


@dataclass
class CachedMetricTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricTargetStore
    entries: dict[str, MetricTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricTarget]:
        return self.inner.list()


def new_cached_metric_target_store(inner: MemoryMetricTargetStore, ttl: int, clock: Clock) -> MetricTargetStore:
    return CachedMetricTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricTargetQuery:
    """Selects metric targets. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricTarget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricTarget]) -> list[MetricTarget]:
        matched: list[MetricTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_targets(store: MetricTargetStore, query: MetricTargetQuery) -> list[MetricTarget]:
    return query.apply(store.list())


class MetricTargetFactor(Protocol):
    """One step of the metric target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricTarget, value: float) -> float: ...


@dataclass
class TieredMetricTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitMetricTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: MetricTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentMetricTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedMetricTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMetricTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MetricTargetEngine:
    """Runs the metric target steps in order and keeps a trace of each."""

    steps: list[MetricTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MetricTarget) -> float:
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

    def evaluate_all(self, items: list[MetricTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_metric_target_engine(flags: Registry) -> MetricTargetEngine:
    return MetricTargetEngine(
        steps=[TieredMetricTargetAdjuster(bounds=[143.0, 2151.0, 7044.0], rates=[0.92, 0.9, 0.99]), UnitMetricTargetAdjuster(factors={"south": 0.81, "east": 0.71, "west": 1.03}), PercentMetricTargetAdjuster(percent=-16.2), FlaggedMetricTargetAdjuster(flags=flags, flag="metric-target-capped", percent=6.4), CapMetricTargetAdjuster(cap=1639.0)],
        trace=[],
        floor=2.5,
        ceiling=9475.3,
    )


@dataclass
class MetricTargetView:
    """How screens and exports show a metric target."""

    code_text: str
    name: str
    unit: str
    timezone: str
    sample_rate: str
    active: str
    watermark_text: str
    cost: str
    dataset_id: str
    status_label: str


def to_metric_target_view(item: MetricTarget) -> MetricTargetView:
    return MetricTargetView(
        code_text=item.code,
        name=truncate(item.name, 40),
        unit=truncate(item.unit, 64),
        timezone=item.timezone,
        sample_rate=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        watermark_text=str(item.watermark),
        cost=format(item.cost, ".2f"),
        dataset_id=truncate(item.dataset_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_metric_target_views(items: list[MetricTarget]) -> list[MetricTargetView]:
    views: list[MetricTargetView] = []
    for item in items:
        views.append(to_metric_target_view(item))
    return views


def sum_metric_target_view(view: MetricTargetView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_watermark = int(view.watermark_text)
    parsed_cost = float(view.cost)
    return parsed_sample_rate + float(parsed_watermark) + parsed_cost


def metric_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_metric_target_code(code: str) -> str:
    """Puts a metric target code in its canonical MT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MT-"):
        return clean
    return f"MT-{clean.replace(' ', '-')}"


def summarize_analysis_mappings_for_target(items: list[AnalysisMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_metric_targets_from_mapping(items: list[AnalysisMapping]) -> list[MetricTarget]:
    out: list[MetricTarget] = []
    for item in items:
        derived = new_metric_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_metric_target(item: MetricTarget) -> str:
    return classify_analysis_manifest(item.adjusted_load())
