"""Primary partition plan forecasts: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryPartitionPlanForecastStatus(StrEnum):
    """Where a primary partition plan forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryPartitionPlanForecast:
    """One primary partition plan forecast, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    threshold: float
    floor_value: float
    timezone: str
    column: str
    dataset_id: str
    grace_days: int
    status: PrimaryPartitionPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPartitionPlanForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPartitionPlanForecastStatus) -> bool:
        match self.status:
            case PrimaryPartitionPlanForecastStatus.OPEN:
                return next_ == PrimaryPartitionPlanForecastStatus.IN_REVIEW or next_ == PrimaryPartitionPlanForecastStatus.ARCHIVED
            case PrimaryPartitionPlanForecastStatus.IN_REVIEW:
                return next_ == PrimaryPartitionPlanForecastStatus.REOPENED
            case PrimaryPartitionPlanForecastStatus.RESOLVED:
                match next_:
                    case PrimaryPartitionPlanForecastStatus.REOPENED:
                        return True
                return False
            case PrimaryPartitionPlanForecastStatus.REOPENED:
                return next_ == PrimaryPartitionPlanForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryPartitionPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary partition plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(self.floor_value - self.threshold, 2)

    def copy(self) -> PrimaryPartitionPlanForecast:
        return PrimaryPartitionPlanForecast(
            code=self.code,
            name=self.name,
            visible=self.visible,
            threshold=self.threshold,
            floor_value=self.floor_value,
            timezone=self.timezone,
            column=self.column,
            dataset_id=self.dataset_id,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_partition_plan_forecast(code: str, name: str) -> PrimaryPartitionPlanForecast:
    """Starts a primary partition plan forecast in status open."""
    return PrimaryPartitionPlanForecast(
        code=code,
        name=name,
        visible=False,
        threshold=0.0,
        floor_value=0.0,
        timezone="",
        column="",
        dataset_id="",
        grace_days=0,
        status=PrimaryPartitionPlanForecastStatus.OPEN,
    )


class PrimaryPartitionPlanForecastRule(Protocol):
    """A rule a primary partition plan forecast must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPartitionPlanForecast) -> list[str]: ...


@dataclass
class PrimaryPartitionPlanForecastRequiredNameRule:
    message: str

    def check(self, item: PrimaryPartitionPlanForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPartitionPlanForecastAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: PrimaryPartitionPlanForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is unknown"]
        return []


@dataclass
class PrimaryPartitionPlanForecastGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryPartitionPlanForecast) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryPartitionPlanForecastCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryPartitionPlanForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryPartitionPlanForecastValidator:
    """Runs every rule of a primary partition plan forecast."""

    rules: list[PrimaryPartitionPlanForecastRule]

    def validate(self, item: PrimaryPartitionPlanForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryPartitionPlanForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPartitionPlanForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_partition_plan_forecast_validator() -> PrimaryPartitionPlanForecastValidator:
    return PrimaryPartitionPlanForecastValidator(
        rules=[PrimaryPartitionPlanForecastRequiredNameRule(message="primary partition plan forecast needs this field"), PrimaryPartitionPlanForecastAllowedDatasetIdRule(allowed=["capped", "tiered"]), PrimaryPartitionPlanForecastGraceDaysRangeRule(min=255, max=1000), PrimaryPartitionPlanForecastCodePrefixRule(prefix="Q")],
    )


class PrimaryPartitionPlanForecastStore(Protocol):
    """Keeps primary partition plan forecasts by code."""

    def find(self, code: str) -> PrimaryPartitionPlanForecast | None: ...

    def save(self, item: PrimaryPartitionPlanForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPartitionPlanForecast]: ...


@dataclass
class MemoryPrimaryPartitionPlanForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPartitionPlanForecast]
    order: list[str]

    def find(self, code: str) -> PrimaryPartitionPlanForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPartitionPlanForecast) -> None:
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

    def list(self) -> list[PrimaryPartitionPlanForecast]:
        out: list[PrimaryPartitionPlanForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_partition_plan_forecast_store() -> PrimaryPartitionPlanForecastStore:
    return MemoryPrimaryPartitionPlanForecastStore(items={}, order=[])


@dataclass
class CachedPrimaryPartitionPlanForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPartitionPlanForecastStore
    entries: dict[str, PrimaryPartitionPlanForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPartitionPlanForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPartitionPlanForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPartitionPlanForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPartitionPlanForecast]:
        return self.inner.list()


def new_cached_primary_partition_plan_forecast_store(
    inner: MemoryPrimaryPartitionPlanForecastStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPartitionPlanForecastStore:
    return CachedPrimaryPartitionPlanForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPartitionPlanForecastQuery:
    """Selects primary partition plan forecasts. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPartitionPlanForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPartitionPlanForecast]) -> list[PrimaryPartitionPlanForecast]:
        matched: list[PrimaryPartitionPlanForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_partition_plan_forecasts(
    store: PrimaryPartitionPlanForecastStore,
    query: PrimaryPartitionPlanForecastQuery,
) -> list[PrimaryPartitionPlanForecast]:
    return query.apply(store.list())


class PrimaryPartitionPlanForecastAdjuster(Protocol):
    """One step of the primary partition plan forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPartitionPlanForecast, value: float) -> float: ...


@dataclass
class RoundingPrimaryPartitionPlanForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryPartitionPlanForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NamePrimaryPartitionPlanForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryPartitionPlanForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryPartitionPlanForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPartitionPlanForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryPartitionPlanForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryPartitionPlanForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryPartitionPlanForecastEngine:
    """Runs the primary partition plan forecast steps in order and keeps a trace of each."""

    steps: list[PrimaryPartitionPlanForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryPartitionPlanForecast) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[PrimaryPartitionPlanForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_partition_plan_forecast_engine() -> PrimaryPartitionPlanForecastEngine:
    return PrimaryPartitionPlanForecastEngine(
        steps=[RoundingPrimaryPartitionPlanForecastAdjuster(step=0.05), NamePrimaryPartitionPlanForecastAdjuster(factors={"online": 0.91}), PercentPrimaryPartitionPlanForecastAdjuster(percent=-19.7), TieredPrimaryPartitionPlanForecastAdjuster(bounds=[4706.0, 5557.0, 7123.0], rates=[0.9, 1.1, 1.02])],
        trace=[],
        floor=2.5,
        ceiling=58082.4,
    )


@dataclass
class PrimaryPartitionPlanForecastView:
    """How screens and exports show a primary partition plan forecast."""

    code: str
    name: str
    visible: str
    threshold: str
    floor_value: str
    timezone_text: str
    column: str
    dataset_id: str
    grace_days: str
    status_label: str


def to_primary_partition_plan_forecast_view(item: PrimaryPartitionPlanForecast) -> PrimaryPartitionPlanForecastView:
    return PrimaryPartitionPlanForecastView(
        code=item.code,
        name=truncate(item.name, 120),
        visible=f"{item.visible}",
        threshold=format(item.threshold, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        timezone_text=item.timezone,
        column=item.column,
        dataset_id=truncate(item.dataset_id, 80),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_partition_plan_forecast_views(
    items: list[PrimaryPartitionPlanForecast],
) -> list[PrimaryPartitionPlanForecastView]:
    views: list[PrimaryPartitionPlanForecastView] = []
    for item in items:
        views.append(to_primary_partition_plan_forecast_view(item))
    return views


def sum_primary_partition_plan_forecast_view(view: PrimaryPartitionPlanForecastView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_floor_value = float(view.floor_value)
    parsed_grace_days = int(view.grace_days)
    return parsed_threshold + parsed_floor_value + float(parsed_grace_days)


@dataclass
class PrimaryPartitionPlanForecastWorkflow:
    """Moves primary partition plan forecasts through their life cycle and keeps a journal of what it did."""

    store: PrimaryPartitionPlanForecastStore
    validator: PrimaryPartitionPlanForecastValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryPartitionPlanForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary partition plan forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryPartitionPlanForecastStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary partition plan forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryPartitionPlanForecastStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary partition plan forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_primary_partition_plan_forecast_workflow(
    store: PrimaryPartitionPlanForecastStore,
    clock: Clock,
) -> PrimaryPartitionPlanForecastWorkflow:
    return PrimaryPartitionPlanForecastWorkflow(
        store=store,
        validator=default_primary_partition_plan_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_partition_plan_forecast_engine(),
    )


def merge_primary_partition_plan_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_partition_plan_forecast_code(code: str) -> str:
    """Puts a primary partition plan forecast code in its canonical PPPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPPF-"):
        return clean
    return f"PPPF-{clean.replace(' ', '-')}"
