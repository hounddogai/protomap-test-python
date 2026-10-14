"""Scheduled storage tier forecasts: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledStorageTierForecastStatus(StrEnum):
    """Where a scheduled storage tier forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledStorageTierForecast:
    """The record of a scheduled storage tier forecast and its current status."""

    code: str
    title: str
    minimum: float
    sequence: int
    amount: float
    country: str
    grace_days: int
    model_id: str
    null_ratio: float
    updated_at: int
    notes: str
    status: ScheduledStorageTierForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStorageTierForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStorageTierForecastStatus) -> bool:
        match self.status:
            case ScheduledStorageTierForecastStatus.CREATED:
                return next_ == ScheduledStorageTierForecastStatus.PUBLISHED
            case ScheduledStorageTierForecastStatus.VALIDATED:
                match next_:
                    case ScheduledStorageTierForecastStatus.RETIRED:
                        return True
                return False
            case ScheduledStorageTierForecastStatus.PUBLISHED:
                return next_ == ScheduledStorageTierForecastStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledStorageTierForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled storage tier forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled storage tier forecast'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.sequence) - self.amount, 2)

    def copy(self) -> ScheduledStorageTierForecast:
        return ScheduledStorageTierForecast(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            sequence=self.sequence,
            amount=self.amount,
            country=self.country,
            grace_days=self.grace_days,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            updated_at=self.updated_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_storage_tier_forecast(code: str, title: str) -> ScheduledStorageTierForecast:
    """Starts a scheduled storage tier forecast in status created."""
    return ScheduledStorageTierForecast(
        code=code,
        title=title,
        minimum=0.0,
        sequence=0,
        amount=0.0,
        country="",
        grace_days=0,
        model_id="",
        null_ratio=0.0,
        updated_at=0,
        notes="",
        status=ScheduledStorageTierForecastStatus.CREATED,
    )


class ScheduledStorageTierForecastRule(Protocol):
    """A rule a scheduled storage tier forecast must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledStorageTierForecast) -> list[str]: ...


@dataclass
class ScheduledStorageTierForecastRequiredCountryRule:
    message: str

    def check(self, item: ScheduledStorageTierForecast) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStorageTierForecastRequiredTitleRule:
    message: str

    def check(self, item: ScheduledStorageTierForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStorageTierForecastTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierForecastCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierForecastValidator:
    """Runs every rule of a scheduled storage tier forecast."""

    rules: list[ScheduledStorageTierForecastRule]

    def validate(self, item: ScheduledStorageTierForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledStorageTierForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledStorageTierForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_storage_tier_forecast_validator() -> ScheduledStorageTierForecastValidator:
    return ScheduledStorageTierForecastValidator(
        rules=[ScheduledStorageTierForecastRequiredCountryRule(message="scheduled storage tier forecast needs this field"), ScheduledStorageTierForecastRequiredTitleRule(message="scheduled storage tier forecast needs an entry"), ScheduledStorageTierForecastTitleLengthRule(max_length=3600), ScheduledStorageTierForecastCodeLengthRule(max_length=32)],
    )


class ScheduledStorageTierForecastStore(Protocol):
    """Keeps scheduled storage tier forecasts by code."""

    def find(self, code: str) -> ScheduledStorageTierForecast | None: ...

    def save(self, item: ScheduledStorageTierForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledStorageTierForecast]: ...


@dataclass
class MemoryScheduledStorageTierForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledStorageTierForecast]
    order: list[str]

    def find(self, code: str) -> ScheduledStorageTierForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledStorageTierForecast) -> None:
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

    def list(self) -> list[ScheduledStorageTierForecast]:
        out: list[ScheduledStorageTierForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_storage_tier_forecast_store() -> ScheduledStorageTierForecastStore:
    return MemoryScheduledStorageTierForecastStore(items={}, order=[])


@dataclass
class CachedScheduledStorageTierForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledStorageTierForecastStore
    entries: dict[str, ScheduledStorageTierForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledStorageTierForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledStorageTierForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledStorageTierForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledStorageTierForecast]:
        return self.inner.list()


def new_cached_scheduled_storage_tier_forecast_store(
    inner: MemoryScheduledStorageTierForecastStore,
    ttl: int,
    clock: Clock,
) -> ScheduledStorageTierForecastStore:
    return CachedScheduledStorageTierForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledStorageTierForecastQuery:
    """Selects scheduled storage tier forecasts. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledStorageTierForecast) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledStorageTierForecast]) -> list[ScheduledStorageTierForecast]:
        matched: list[ScheduledStorageTierForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_storage_tier_forecasts(
    store: ScheduledStorageTierForecastStore,
    query: ScheduledStorageTierForecastQuery,
) -> list[ScheduledStorageTierForecast]:
    return query.apply(store.list())


@dataclass
class ScheduledStorageTierForecastReport:
    """Totals of scheduled storage tier forecasts by country."""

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


def build_scheduled_storage_tier_forecast_report(
    title: str,
    items: list[ScheduledStorageTierForecast],
    clock: Clock,
) -> ScheduledStorageTierForecastReport:
    groups: dict[str, list[ScheduledStorageTierForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledStorageTierForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return ScheduledStorageTierForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_storage_tier_forecast(score: float) -> str:
    """Names the band a scheduled storage tier forecast score falls in."""
    if score < 21.6:
        return "critical"
    if score < 24.9:
        return "ok"
    if score < 44.4:
        return "elevated"
    if score < 77.3:
        return "medium"
    return "low"


def probe_scheduled_storage_tier_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-storage-tier-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
