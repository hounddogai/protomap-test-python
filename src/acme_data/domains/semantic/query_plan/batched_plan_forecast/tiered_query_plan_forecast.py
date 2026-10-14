"""Tiered query plan forecasts: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class TieredQueryPlanForecastStatus(StrEnum):
    """Where a tiered query plan forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredQueryPlanForecast:
    """A tiered query plan forecast as the query plan team keeps it."""

    code: str
    label: str
    duration_minutes: int
    attempts: int
    limit: int
    tags: list[str]
    locale: str
    created_at: int
    owner_team: str
    segment: str
    status: TieredQueryPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryPlanForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryPlanForecastStatus) -> bool:
        match self.status:
            case TieredQueryPlanForecastStatus.IDLE:
                match next_:
                    case TieredQueryPlanForecastStatus.DRAINING:
                        return True
                return False
            case TieredQueryPlanForecastStatus.WARMING:
                return next_ == TieredQueryPlanForecastStatus.DRAINING
            case TieredQueryPlanForecastStatus.READY:
                match next_:
                    case TieredQueryPlanForecastStatus.DRAINING | TieredQueryPlanForecastStatus.STOPPED:
                        return True
                return False
            case TieredQueryPlanForecastStatus.DRAINING:
                match next_:
                    case TieredQueryPlanForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredQueryPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered query plan forecast'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.limit) + float(self.duration_minutes), 2)

    def copy(self) -> TieredQueryPlanForecast:
        return TieredQueryPlanForecast(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            attempts=self.attempts,
            limit=self.limit,
            tags=self.tags,
            locale=self.locale,
            created_at=self.created_at,
            owner_team=self.owner_team,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_query_plan_forecast(code: str, label: str) -> TieredQueryPlanForecast:
    """Starts a tiered query plan forecast in status idle."""
    return TieredQueryPlanForecast(
        code=code,
        label=label,
        duration_minutes=0,
        attempts=0,
        limit=0,
        tags=[],
        locale="",
        created_at=0,
        owner_team="",
        segment="",
        status=TieredQueryPlanForecastStatus.IDLE,
    )


class TieredQueryPlanForecastRule(Protocol):
    """A rule a tiered query plan forecast must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryPlanForecast) -> list[str]: ...


@dataclass
class TieredQueryPlanForecastRequiredOwnerTeamRule:
    message: str

    def check(self, item: TieredQueryPlanForecast) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanForecastRequiredCodeRule:
    message: str

    def check(self, item: TieredQueryPlanForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanForecastRequiredLabelRule:
    message: str

    def check(self, item: TieredQueryPlanForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryPlanForecastDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: TieredQueryPlanForecast) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredQueryPlanForecastOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TieredQueryPlanForecast) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryPlanForecastLocaleLengthRule:
    max_length: int

    def check(self, item: TieredQueryPlanForecast) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryPlanForecastValidator:
    """Runs every rule of a tiered query plan forecast."""

    rules: list[TieredQueryPlanForecastRule]

    def validate(self, item: TieredQueryPlanForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredQueryPlanForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryPlanForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_plan_forecast_validator() -> TieredQueryPlanForecastValidator:
    return TieredQueryPlanForecastValidator(
        rules=[TieredQueryPlanForecastRequiredOwnerTeamRule(message="tiered query plan forecast needs this field"), TieredQueryPlanForecastRequiredCodeRule(message="tiered query plan forecast needs a value"), TieredQueryPlanForecastRequiredLabelRule(message="tiered query plan forecast needs an entry"), TieredQueryPlanForecastDurationMinutesRangeRule(min=32, max=80), TieredQueryPlanForecastOwnerTeamLengthRule(max_length=3600), TieredQueryPlanForecastLocaleLengthRule(max_length=3600)],
    )


class TieredQueryPlanForecastStore(Protocol):
    """Keeps tiered query plan forecasts by code."""

    def find(self, code: str) -> TieredQueryPlanForecast | None: ...

    def save(self, item: TieredQueryPlanForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQueryPlanForecast]: ...


@dataclass
class MemoryTieredQueryPlanForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQueryPlanForecast]
    order: list[str]

    def find(self, code: str) -> TieredQueryPlanForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQueryPlanForecast) -> None:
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

    def list(self) -> list[TieredQueryPlanForecast]:
        out: list[TieredQueryPlanForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_query_plan_forecast_store() -> TieredQueryPlanForecastStore:
    return MemoryTieredQueryPlanForecastStore(items={}, order=[])


@dataclass
class CachedTieredQueryPlanForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQueryPlanForecastStore
    entries: dict[str, TieredQueryPlanForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQueryPlanForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQueryPlanForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQueryPlanForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQueryPlanForecast]:
        return self.inner.list()


def new_cached_tiered_query_plan_forecast_store(
    inner: MemoryTieredQueryPlanForecastStore,
    ttl: int,
    clock: Clock,
) -> TieredQueryPlanForecastStore:
    return CachedTieredQueryPlanForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQueryPlanForecastQuery:
    """Selects tiered query plan forecasts. Empty fields match all."""

    locale: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQueryPlanForecast) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQueryPlanForecast]) -> list[TieredQueryPlanForecast]:
        matched: list[TieredQueryPlanForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_query_plan_forecasts(
    store: TieredQueryPlanForecastStore,
    query: TieredQueryPlanForecastQuery,
) -> list[TieredQueryPlanForecast]:
    return query.apply(store.list())


class TieredQueryPlanForecastAdjuster(Protocol):
    """One step of the tiered query plan forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredQueryPlanForecast, value: float) -> float: ...


@dataclass
class FlaggedTieredQueryPlanForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredQueryPlanForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanForecastDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: TieredQueryPlanForecast, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapTieredQueryPlanForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredQueryPlanForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredQueryPlanForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredQueryPlanForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredQueryPlanForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredQueryPlanForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleTieredQueryPlanForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: TieredQueryPlanForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQueryPlanForecastEngine:
    """Runs the tiered query plan forecast steps in order and keeps a trace of each."""

    steps: list[TieredQueryPlanForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredQueryPlanForecast) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredQueryPlanForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_query_plan_forecast_engine(flags: Registry) -> TieredQueryPlanForecastEngine:
    return TieredQueryPlanForecastEngine(
        steps=[FlaggedTieredQueryPlanForecastAdjuster(flags=flags, flag="tiered-query-plan-forecast-fallback", percent=1.5), TieredQueryPlanForecastDurationMinutesOffsetAdjuster(weight=0.04), CapTieredQueryPlanForecastAdjuster(cap=11847.0), PercentTieredQueryPlanForecastAdjuster(percent=-2.0), MinimumTieredQueryPlanForecastAdjuster(minimum=0.0), LocaleTieredQueryPlanForecastAdjuster(factors={"east": 1.37})],
        trace=[],
        floor=3.5,
        ceiling=23976.4,
    )


@dataclass
class TieredQueryPlanForecastView:
    """How screens and exports show a tiered query plan forecast."""

    code: str
    label: str
    duration_minutes_text: str
    attempts: str
    limit: str
    locale: str
    created_at: str
    owner_team: str
    segment: str
    status_label: str


def to_tiered_query_plan_forecast_view(item: TieredQueryPlanForecast) -> TieredQueryPlanForecastView:
    return TieredQueryPlanForecastView(
        code=item.code,
        label=item.label,
        duration_minutes_text=str(item.duration_minutes),
        attempts=str(item.attempts),
        limit=str(item.limit),
        locale=truncate(item.locale, 64),
        created_at=str(item.created_at),
        owner_team=truncate(item.owner_team, 80),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_query_plan_forecast_views(items: list[TieredQueryPlanForecast]) -> list[TieredQueryPlanForecastView]:
    views: list[TieredQueryPlanForecastView] = []
    for item in items:
        views.append(to_tiered_query_plan_forecast_view(item))
    return views


def sum_tiered_query_plan_forecast_view(view: TieredQueryPlanForecastView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_attempts = int(view.attempts)
    parsed_limit = int(view.limit)
    return float(parsed_duration_minutes) + float(parsed_attempts) + float(parsed_limit)


@dataclass
class TieredQueryPlanForecastManager:
    """Moves tiered query plan forecasts through their life cycle and keeps a journal of what it did."""

    store: TieredQueryPlanForecastStore
    validator: TieredQueryPlanForecastValidator
    clock: Clock
    journal: list[str]
    engine: TieredQueryPlanForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query plan forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredQueryPlanForecastStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query plan forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredQueryPlanForecastStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query plan forecast {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_query_plan_forecast_manager(
    store: TieredQueryPlanForecastStore,
    clock: Clock,
    flags: Registry,
) -> TieredQueryPlanForecastManager:
    return TieredQueryPlanForecastManager(
        store=store,
        validator=default_tiered_query_plan_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_query_plan_forecast_engine(flags),
    )


def tiered_query_plan_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def tiered_query_plan_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_query_plan_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60025.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60025.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_query_plan_forecast(score: float) -> str:
    """Names the band a tiered query plan forecast score falls in."""
    if score < 11.6:
        return "high"
    if score < 53.3:
        return "minimal"
    return "medium"
