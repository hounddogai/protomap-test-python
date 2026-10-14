"""Tiered shadow forecasts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class TieredShadowForecastStatus(StrEnum):
    """Where a tiered shadow forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredShadowForecast:
    """One tiered shadow forecast, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    limit: int
    active: bool
    attempts: int
    owner_team: str
    tags: list[str]
    row_count: int
    title: str
    updated_at: int
    status: TieredShadowForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredShadowForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredShadowForecastStatus) -> bool:
        match self.status:
            case TieredShadowForecastStatus.CREATED:
                match next_:
                    case TieredShadowForecastStatus.RETIRED:
                        return True
                return False
            case TieredShadowForecastStatus.VALIDATED:
                match next_:
                    case TieredShadowForecastStatus.PUBLISHED | TieredShadowForecastStatus.RETIRED:
                        return True
                return False
            case TieredShadowForecastStatus.PUBLISHED:
                return next_ == TieredShadowForecastStatus.RETIRED
        return False

    def move_to(self, next_: TieredShadowForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered shadow forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.limit) + float(self.updated_at), 2)

    def copy(self) -> TieredShadowForecast:
        return TieredShadowForecast(
            code=self.code,
            label=self.label,
            approved=self.approved,
            limit=self.limit,
            active=self.active,
            attempts=self.attempts,
            owner_team=self.owner_team,
            tags=self.tags,
            row_count=self.row_count,
            title=self.title,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_shadow_forecast(code: str, label: str) -> TieredShadowForecast:
    """Starts a tiered shadow forecast in status created."""
    return TieredShadowForecast(
        code=code,
        label=label,
        approved=False,
        limit=0,
        active=False,
        attempts=0,
        owner_team="",
        tags=[],
        row_count=0,
        title="",
        updated_at=0,
        status=TieredShadowForecastStatus.CREATED,
    )


class TieredShadowForecastRule(Protocol):
    """A rule a tiered shadow forecast must pass. Check returns its problems, or none."""

    def check(self, item: TieredShadowForecast) -> list[str]: ...


@dataclass
class TieredShadowForecastUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredShadowForecast) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredShadowForecastLabelLengthRule:
    max_length: int

    def check(self, item: TieredShadowForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredShadowForecastApprovedGuardRule:
    limit: int

    def check(self, item: TieredShadowForecast) -> list[str]:
        if item.approved and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while approved"]
        return []


@dataclass
class TieredShadowForecastRequiredCodeRule:
    message: str

    def check(self, item: TieredShadowForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredShadowForecastValidator:
    """Runs every rule of a tiered shadow forecast."""

    rules: list[TieredShadowForecastRule]

    def validate(self, item: TieredShadowForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredShadowForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredShadowForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_shadow_forecast_validator() -> TieredShadowForecastValidator:
    return TieredShadowForecastValidator(
        rules=[TieredShadowForecastUpdatedAtRangeRule(min=3600, max=3600), TieredShadowForecastLabelLengthRule(max_length=16), TieredShadowForecastApprovedGuardRule(limit=64), TieredShadowForecastRequiredCodeRule(message="tiered shadow forecast needs this field")],
    )


class TieredShadowForecastStore(Protocol):
    """Keeps tiered shadow forecasts by code."""

    def find(self, code: str) -> TieredShadowForecast | None: ...

    def save(self, item: TieredShadowForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredShadowForecast]: ...


@dataclass
class MemoryTieredShadowForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredShadowForecast]
    order: list[str]

    def find(self, code: str) -> TieredShadowForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredShadowForecast) -> None:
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

    def list(self) -> list[TieredShadowForecast]:
        out: list[TieredShadowForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_shadow_forecast_store() -> TieredShadowForecastStore:
    return MemoryTieredShadowForecastStore(items={}, order=[])


@dataclass
class CachedTieredShadowForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredShadowForecastStore
    entries: dict[str, TieredShadowForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredShadowForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredShadowForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredShadowForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredShadowForecast]:
        return self.inner.list()


def new_cached_tiered_shadow_forecast_store(
    inner: MemoryTieredShadowForecastStore,
    ttl: int,
    clock: Clock,
) -> TieredShadowForecastStore:
    return CachedTieredShadowForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredShadowForecastQuery:
    """Selects tiered shadow forecasts. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredShadowForecast) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredShadowForecast]) -> list[TieredShadowForecast]:
        matched: list[TieredShadowForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_shadow_forecasts(
    store: TieredShadowForecastStore,
    query: TieredShadowForecastQuery,
) -> list[TieredShadowForecast]:
    return query.apply(store.list())


class TieredShadowForecastFactor(Protocol):
    """One step of the tiered shadow forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredShadowForecast, value: float) -> float: ...


@dataclass
class PercentTieredShadowForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredShadowForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredShadowForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredShadowForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamTieredShadowForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredShadowForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredShadowForecastEngine:
    """Runs the tiered shadow forecast steps in order and keeps a trace of each."""

    steps: list[TieredShadowForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredShadowForecast) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[TieredShadowForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_shadow_forecast_engine() -> TieredShadowForecastEngine:
    return TieredShadowForecastEngine(
        steps=[PercentTieredShadowForecastAdjuster(percent=-2.3), TieredTieredShadowForecastAdjuster(bounds=[6187.0, 6615.0], rates=[0.96, 1.04]), OwnerTeamTieredShadowForecastAdjuster(factors={"central": 1.4})],
        trace=[],
        floor=3.0,
        ceiling=27812.6,
    )


@dataclass
class TieredShadowForecastView:
    """How screens and exports show a tiered shadow forecast."""

    code: str
    label: str
    approved_text: str
    limit: str
    active_text: str
    attempts: str
    owner_team: str
    row_count_text: str
    title: str
    updated_at: str
    status_label: str


def to_tiered_shadow_forecast_view(item: TieredShadowForecast) -> TieredShadowForecastView:
    return TieredShadowForecastView(
        code=item.code,
        label=truncate(item.label, 40),
        approved_text=f"{item.approved}",
        limit=str(item.limit),
        active_text=f"{item.active}",
        attempts=str(item.attempts),
        owner_team=item.owner_team,
        row_count_text=str(item.row_count),
        title=item.title,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_shadow_forecast_views(items: list[TieredShadowForecast]) -> list[TieredShadowForecastView]:
    views: list[TieredShadowForecastView] = []
    for item in items:
        views.append(to_tiered_shadow_forecast_view(item))
    return views


def sum_tiered_shadow_forecast_view(view: TieredShadowForecastView) -> float:
    parsed_limit = int(view.limit)
    parsed_attempts = int(view.attempts)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_limit) + float(parsed_attempts) + float(parsed_row_count)


def tiered_shadow_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_tiered_shadow_forecast(score: float) -> str:
    """Names the band a tiered shadow forecast score falls in."""
    if score < 39.8:
        return "critical"
    if score < 69.9:
        return "low"
    if score < 77.4:
        return "medium"
    return "elevated"
