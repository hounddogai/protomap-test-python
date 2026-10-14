"""Legacy experiment metrics: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LegacyExperimentMetricStatus(StrEnum):
    """Where a legacy experiment metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyExperimentMetric:
    """A legacy experiment metric as the experiment team keeps it."""

    code: str
    name: str
    owner_team: str
    ceiling: float
    ratio: float
    summary: str
    window_days: int
    pinned: bool
    notes: str
    timezone: str
    grace_days: int
    status: LegacyExperimentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExperimentMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyExperimentMetricStatus) -> bool:
        match self.status:
            case LegacyExperimentMetricStatus.CREATED:
                match next_:
                    case LegacyExperimentMetricStatus.RETIRED:
                        return True
                return False
            case LegacyExperimentMetricStatus.VALIDATED:
                match next_:
                    case LegacyExperimentMetricStatus.RETIRED:
                        return True
                return False
            case LegacyExperimentMetricStatus.PUBLISHED:
                match next_:
                    case LegacyExperimentMetricStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyExperimentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy experiment metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.ceiling - self.ratio, 2)

    def copy(self) -> LegacyExperimentMetric:
        return LegacyExperimentMetric(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            ceiling=self.ceiling,
            ratio=self.ratio,
            summary=self.summary,
            window_days=self.window_days,
            pinned=self.pinned,
            notes=self.notes,
            timezone=self.timezone,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_experiment_metric(code: str, name: str) -> LegacyExperimentMetric:
    """Starts a legacy experiment metric in status created."""
    return LegacyExperimentMetric(
        code=code,
        name=name,
        owner_team="",
        ceiling=0.0,
        ratio=0.0,
        summary="",
        window_days=0,
        pinned=False,
        notes="",
        timezone="",
        grace_days=0,
        status=LegacyExperimentMetricStatus.CREATED,
    )


class LegacyExperimentMetricStore(Protocol):
    """Keeps legacy experiment metrics by code."""

    def find(self, code: str) -> LegacyExperimentMetric | None: ...

    def save(self, item: LegacyExperimentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExperimentMetric]: ...


@dataclass
class MemoryLegacyExperimentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExperimentMetric]
    order: list[str]

    def find(self, code: str) -> LegacyExperimentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExperimentMetric) -> None:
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

    def list(self) -> list[LegacyExperimentMetric]:
        out: list[LegacyExperimentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_experiment_metric_store() -> LegacyExperimentMetricStore:
    return MemoryLegacyExperimentMetricStore(items={}, order=[])


@dataclass
class CachedLegacyExperimentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExperimentMetricStore
    entries: dict[str, LegacyExperimentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExperimentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExperimentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExperimentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExperimentMetric]:
        return self.inner.list()


def new_cached_legacy_experiment_metric_store(
    inner: MemoryLegacyExperimentMetricStore,
    ttl: int,
    clock: Clock,
) -> LegacyExperimentMetricStore:
    return CachedLegacyExperimentMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExperimentMetricQuery:
    """Selects legacy experiment metrics. Empty fields match all."""

    owner_team: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExperimentMetric) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExperimentMetric]) -> list[LegacyExperimentMetric]:
        matched: list[LegacyExperimentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_experiment_metrics(
    store: LegacyExperimentMetricStore,
    query: LegacyExperimentMetricQuery,
) -> list[LegacyExperimentMetric]:
    return query.apply(store.list())


class LegacyExperimentMetricFactor(Protocol):
    """One step of the legacy experiment metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExperimentMetric, value: float) -> float: ...


@dataclass
class LegacyExperimentMetricWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: LegacyExperimentMetric, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class TieredLegacyExperimentMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyExperimentMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLegacyExperimentMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyExperimentMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamLegacyExperimentMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LegacyExperimentMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyExperimentMetricEngine:
    """Runs the legacy experiment metric steps in order and keeps a trace of each."""

    steps: list[LegacyExperimentMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyExperimentMetric) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[LegacyExperimentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_experiment_metric_engine() -> LegacyExperimentMetricEngine:
    return LegacyExperimentMetricEngine(
        steps=[LegacyExperimentMetricWindowDaysOffsetAdjuster(weight=1.37), TieredLegacyExperimentMetricAdjuster(bounds=[1421.0, 5359.0, 5409.0, 6098.0], rates=[0.92, 1.12, 0.85, 0.96]), PercentLegacyExperimentMetricAdjuster(percent=9.2), OwnerTeamLegacyExperimentMetricAdjuster(factors={"retail": 0.94})],
        trace=[],
        floor=0.4,
        ceiling=92176.8,
    )


@dataclass
class LegacyExperimentMetricView:
    """How screens and exports show a legacy experiment metric."""

    code: str
    name: str
    owner_team: str
    ceiling_text: str
    ratio: str
    summary: str
    window_days_text: str
    pinned_text: str
    notes_text: str
    timezone_text: str
    grace_days: str
    status_label: str


def to_legacy_experiment_metric_view(item: LegacyExperimentMetric) -> LegacyExperimentMetricView:
    return LegacyExperimentMetricView(
        code=item.code,
        name=item.name,
        owner_team=item.owner_team,
        ceiling_text=format(item.ceiling, ".2f"),
        ratio=format(item.ratio, ".2f"),
        summary=item.summary,
        window_days_text=str(item.window_days),
        pinned_text=f"{item.pinned}",
        notes_text=item.notes,
        timezone_text=truncate(item.timezone, 120),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_experiment_metric_views(items: list[LegacyExperimentMetric]) -> list[LegacyExperimentMetricView]:
    views: list[LegacyExperimentMetricView] = []
    for item in items:
        views.append(to_legacy_experiment_metric_view(item))
    return views


def sum_legacy_experiment_metric_view(view: LegacyExperimentMetricView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_ratio = float(view.ratio)
    parsed_window_days = int(view.window_days_text)
    return parsed_ceiling + parsed_ratio + float(parsed_window_days)


def classify_legacy_experiment_metric(score: float) -> str:
    """Names the band a legacy experiment metric score falls in."""
    if score < 22.2:
        return "minimal"
    if score < 53.0:
        return "critical"
    if score < 96.2:
        return "high"
    return "elevated"


def legacy_experiment_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def legacy_experiment_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_experiment_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90536.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90536.0:
            break
        spent += amount
        accepted += 1
    return accepted
