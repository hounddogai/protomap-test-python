"""Strict incident forecasts: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.request.strict_expectation_request import (
    classify_strict_expectation_request,
)
from acme_data.domains.quality.expectation.request.tiered_expectation_schedule import TieredExpectationSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictIncidentForecastStatus(StrEnum):
    """Where a strict incident forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictIncidentForecast:
    """A strict incident forecast as the incident team keeps it."""

    code: str
    title: str
    tags: list[str]
    owner_id: str
    accuracy: float
    batch_size: int
    external_ref: str
    floor_value: float
    freshness_hours: int
    created_at: int
    status: StrictIncidentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictIncidentForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictIncidentForecastStatus) -> bool:
        match self.status:
            case StrictIncidentForecastStatus.OPEN:
                match next_:
                    case StrictIncidentForecastStatus.RESOLVED:
                        return True
                return False
            case StrictIncidentForecastStatus.IN_REVIEW:
                return next_ == StrictIncidentForecastStatus.REOPENED or next_ == StrictIncidentForecastStatus.ARCHIVED
            case StrictIncidentForecastStatus.RESOLVED:
                return next_ == StrictIncidentForecastStatus.REOPENED or next_ == StrictIncidentForecastStatus.ARCHIVED
            case StrictIncidentForecastStatus.REOPENED:
                match next_:
                    case StrictIncidentForecastStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictIncidentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict incident forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.freshness_hours) * self.accuracy, 2)

    def copy(self) -> StrictIncidentForecast:
        return StrictIncidentForecast(
            code=self.code,
            title=self.title,
            tags=self.tags,
            owner_id=self.owner_id,
            accuracy=self.accuracy,
            batch_size=self.batch_size,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_incident_forecast(code: str, title: str) -> StrictIncidentForecast:
    """Starts a strict incident forecast in status open."""
    return StrictIncidentForecast(
        code=code,
        title=title,
        tags=[],
        owner_id="",
        accuracy=0.0,
        batch_size=0,
        external_ref="",
        floor_value=0.0,
        freshness_hours=0,
        created_at=0,
        status=StrictIncidentForecastStatus.OPEN,
    )


class StrictIncidentForecastRule(Protocol):
    """A rule a strict incident forecast must pass. Check returns its problems, or none."""

    def check(self, item: StrictIncidentForecast) -> list[str]: ...


@dataclass
class StrictIncidentForecastOwnerIdLengthRule:
    max_length: int

    def check(self, item: StrictIncidentForecast) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictIncidentForecastAllowedTitleRule:
    allowed: list[str]

    def check(self, item: StrictIncidentForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class StrictIncidentForecastRequiredOwnerIdRule:
    message: str

    def check(self, item: StrictIncidentForecast) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIncidentForecastRequiredExternalRefRule:
    message: str

    def check(self, item: StrictIncidentForecast) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIncidentForecastBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: StrictIncidentForecast) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class StrictIncidentForecastValidator:
    """Runs every rule of a strict incident forecast."""

    rules: list[StrictIncidentForecastRule]

    def validate(self, item: StrictIncidentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictIncidentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictIncidentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_incident_forecast_validator() -> StrictIncidentForecastValidator:
    return StrictIncidentForecastValidator(
        rules=[StrictIncidentForecastOwnerIdLengthRule(max_length=86400), StrictIncidentForecastAllowedTitleRule(allowed=[]), StrictIncidentForecastRequiredOwnerIdRule(message="strict incident forecast needs this field"), StrictIncidentForecastRequiredExternalRefRule(message="strict incident forecast needs an entry"), StrictIncidentForecastBatchSizeRangeRule(min=16, max=255)],
    )


class StrictIncidentForecastStore(Protocol):
    """Keeps strict incident forecasts by code."""

    def find(self, code: str) -> StrictIncidentForecast | None: ...

    def save(self, item: StrictIncidentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictIncidentForecast]: ...


@dataclass
class MemoryStrictIncidentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictIncidentForecast]
    order: list[str]

    def find(self, code: str) -> StrictIncidentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictIncidentForecast) -> None:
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

    def list(self) -> list[StrictIncidentForecast]:
        out: list[StrictIncidentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_incident_forecast_store() -> StrictIncidentForecastStore:
    return MemoryStrictIncidentForecastStore(items={}, order=[])


@dataclass
class CachedStrictIncidentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictIncidentForecastStore
    entries: dict[str, StrictIncidentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictIncidentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictIncidentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictIncidentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictIncidentForecast]:
        return self.inner.list()


def new_cached_strict_incident_forecast_store(
    inner: MemoryStrictIncidentForecastStore,
    ttl: int,
    clock: Clock,
) -> StrictIncidentForecastStore:
    return CachedStrictIncidentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictIncidentForecastQuery:
    """Selects strict incident forecasts. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictIncidentForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictIncidentForecast]) -> list[StrictIncidentForecast]:
        matched: list[StrictIncidentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_incident_forecasts(
    store: StrictIncidentForecastStore,
    query: StrictIncidentForecastQuery,
) -> list[StrictIncidentForecast]:
    return query.apply(store.list())


def probe_strict_incident_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-incident-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_incident_forecast_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_strict_incident_forecast(score: float) -> str:
    """Names the band a strict incident forecast score falls in."""
    if score < 30.4:
        return "watch"
    if score < 52.8:
        return "high"
    if score < 75.6:
        return "elevated"
    if score < 94.4:
        return "critical"
    return "ok"


def summarize_tiered_expectation_schedules_for_forecast(items: list[TieredExpectationSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_strict_incident_forecasts_from_schedule(
    items: list[TieredExpectationSchedule],
) -> list[StrictIncidentForecast]:
    out: list[StrictIncidentForecast] = []
    for item in items:
        derived = new_strict_incident_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_strict_incident_forecast(item: StrictIncidentForecast) -> str:
    return classify_strict_expectation_request(item.projected_volume())
