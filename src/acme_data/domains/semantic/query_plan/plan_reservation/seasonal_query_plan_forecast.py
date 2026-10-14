"""Seasonal query plan forecasts: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalQueryPlanForecastStatus(StrEnum):
    """Where a seasonal query plan forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalQueryPlanForecast:
    """The record of a seasonal query plan forecast and its current status."""

    code: str
    name: str
    ends_at: int
    cost: float
    rate: float
    category: str
    status: SeasonalQueryPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryPlanForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryPlanForecastStatus) -> bool:
        match self.status:
            case SeasonalQueryPlanForecastStatus.IDLE:
                return next_ == SeasonalQueryPlanForecastStatus.READY or next_ == SeasonalQueryPlanForecastStatus.STOPPED
            case SeasonalQueryPlanForecastStatus.WARMING:
                match next_:
                    case SeasonalQueryPlanForecastStatus.DRAINING | SeasonalQueryPlanForecastStatus.STOPPED:
                        return True
                return False
            case SeasonalQueryPlanForecastStatus.READY:
                return next_ == SeasonalQueryPlanForecastStatus.DRAINING or next_ == SeasonalQueryPlanForecastStatus.STOPPED
            case SeasonalQueryPlanForecastStatus.DRAINING:
                match next_:
                    case SeasonalQueryPlanForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQueryPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(float(self.ends_at) - self.rate, 2)

    def copy(self) -> SeasonalQueryPlanForecast:
        return SeasonalQueryPlanForecast(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            cost=self.cost,
            rate=self.rate,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_query_plan_forecast(code: str, name: str) -> SeasonalQueryPlanForecast:
    """Starts a seasonal query plan forecast in status idle."""
    return SeasonalQueryPlanForecast(
        code=code,
        name=name,
        ends_at=0,
        cost=0.0,
        rate=0.0,
        category="",
        status=SeasonalQueryPlanForecastStatus.IDLE,
    )


class SeasonalQueryPlanForecastRule(Protocol):
    """A rule a seasonal query plan forecast must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQueryPlanForecast) -> list[str]: ...


@dataclass
class SeasonalQueryPlanForecastCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalQueryPlanForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalQueryPlanForecastEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalQueryPlanForecast) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalQueryPlanForecastNameLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryPlanForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryPlanForecastRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalQueryPlanForecast) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalQueryPlanForecastValidator:
    """Runs every rule of a seasonal query plan forecast."""

    rules: list[SeasonalQueryPlanForecastRule]

    def validate(self, item: SeasonalQueryPlanForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalQueryPlanForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQueryPlanForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_query_plan_forecast_validator() -> SeasonalQueryPlanForecastValidator:
    return SeasonalQueryPlanForecastValidator(
        rules=[SeasonalQueryPlanForecastCodePrefixRule(prefix="Q"), SeasonalQueryPlanForecastEndsAtRangeRule(min=120, max=86400), SeasonalQueryPlanForecastNameLengthRule(max_length=32), SeasonalQueryPlanForecastRateRangeRule(min=7.1, max=841.3)],
    )


class SeasonalQueryPlanForecastStore(Protocol):
    """Keeps seasonal query plan forecasts by code."""

    def find(self, code: str) -> SeasonalQueryPlanForecast | None: ...

    def save(self, item: SeasonalQueryPlanForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQueryPlanForecast]: ...


@dataclass
class MemorySeasonalQueryPlanForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQueryPlanForecast]
    order: list[str]

    def find(self, code: str) -> SeasonalQueryPlanForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQueryPlanForecast) -> None:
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

    def list(self) -> list[SeasonalQueryPlanForecast]:
        out: list[SeasonalQueryPlanForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_query_plan_forecast_store() -> SeasonalQueryPlanForecastStore:
    return MemorySeasonalQueryPlanForecastStore(items={}, order=[])


@dataclass
class CachedSeasonalQueryPlanForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQueryPlanForecastStore
    entries: dict[str, SeasonalQueryPlanForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQueryPlanForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQueryPlanForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQueryPlanForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQueryPlanForecast]:
        return self.inner.list()


def new_cached_seasonal_query_plan_forecast_store(
    inner: MemorySeasonalQueryPlanForecastStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQueryPlanForecastStore:
    return CachedSeasonalQueryPlanForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQueryPlanForecastQuery:
    """Selects seasonal query plan forecasts. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQueryPlanForecast) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQueryPlanForecast]) -> list[SeasonalQueryPlanForecast]:
        matched: list[SeasonalQueryPlanForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_query_plan_forecasts(
    store: SeasonalQueryPlanForecastStore,
    query: SeasonalQueryPlanForecastQuery,
) -> list[SeasonalQueryPlanForecast]:
    return query.apply(store.list())


@dataclass
class SeasonalQueryPlanForecastDesk:
    """Moves seasonal query plan forecasts through their life cycle and keeps a journal of what it did."""

    store: SeasonalQueryPlanForecastStore
    validator: SeasonalQueryPlanForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query plan forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalQueryPlanForecastStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query plan forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalQueryPlanForecastStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_query_plan_forecast_desk(
    store: SeasonalQueryPlanForecastStore,
    clock: Clock,
) -> SeasonalQueryPlanForecastDesk:
    return SeasonalQueryPlanForecastDesk(
        store=store,
        validator=default_seasonal_query_plan_forecast_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_query_plan_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_seasonal_query_plan_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-query-plan-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_query_plan_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14983.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14983.0:
            break
        spent += amount
        accepted += 1
    return accepted
