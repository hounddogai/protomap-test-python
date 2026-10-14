"""Retention forecasts: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RetentionForecastStatus(StrEnum):
    """Where a retention forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RetentionForecast:
    """One retention forecast, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    archived: bool
    sample_rate: float
    approved: bool
    channel: str
    maximum: float
    updated_at: int
    phone: str
    status: RetentionForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionForecastStatus) -> bool:
        match self.status:
            case RetentionForecastStatus.REQUESTED:
                return next_ == RetentionForecastStatus.REVOKED or next_ == RetentionForecastStatus.EXPIRED
            case RetentionForecastStatus.GRANTED:
                match next_:
                    case RetentionForecastStatus.REVOKED | RetentionForecastStatus.EXPIRED:
                        return True
                return False
            case RetentionForecastStatus.REVOKED:
                return next_ == RetentionForecastStatus.EXPIRED
        return False

    def move_to(self, next_: RetentionForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'retention forecast'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.maximum + float(self.updated_at), 2)

    def copy(self) -> RetentionForecast:
        return RetentionForecast(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            archived=self.archived,
            sample_rate=self.sample_rate,
            approved=self.approved,
            channel=self.channel,
            maximum=self.maximum,
            updated_at=self.updated_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_retention_forecast(code: str, name: str) -> RetentionForecast:
    """Starts a retention forecast in status requested."""
    return RetentionForecast(
        code=code,
        name=name,
        feature_name="",
        archived=False,
        sample_rate=0.0,
        approved=False,
        channel="",
        maximum=0.0,
        updated_at=0,
        phone="",
        status=RetentionForecastStatus.REQUESTED,
    )


class RetentionForecastRule(Protocol):
    """A rule a retention forecast must pass. Check returns its problems, or none."""

    def check(self, item: RetentionForecast) -> list[str]: ...


@dataclass
class RetentionForecastRequiredFeatureNameRule:
    message: str

    def check(self, item: RetentionForecast) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionForecastArchivedGuardRule:
    limit: float

    def check(self, item: RetentionForecast) -> list[str]:
        if item.archived and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class RetentionForecastRequiredCodeRule:
    message: str

    def check(self, item: RetentionForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionForecastFeatureNameLengthRule:
    max_length: int

    def check(self, item: RetentionForecast) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionForecastValidator:
    """Runs every rule of a retention forecast."""

    rules: list[RetentionForecastRule]

    def validate(self, item: RetentionForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_forecast_validator() -> RetentionForecastValidator:
    return RetentionForecastValidator(
        rules=[RetentionForecastRequiredFeatureNameRule(message="retention forecast needs an entry"), RetentionForecastArchivedGuardRule(limit=3.1), RetentionForecastRequiredCodeRule(message="retention forecast needs an entry"), RetentionForecastFeatureNameLengthRule(max_length=16)],
    )


class RetentionForecastStore(Protocol):
    """Keeps retention forecasts by code."""

    def find(self, code: str) -> RetentionForecast | None: ...

    def save(self, item: RetentionForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionForecast]: ...


@dataclass
class MemoryRetentionForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionForecast]
    order: list[str]

    def find(self, code: str) -> RetentionForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionForecast) -> None:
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

    def list(self) -> list[RetentionForecast]:
        out: list[RetentionForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_forecast_store() -> RetentionForecastStore:
    return MemoryRetentionForecastStore(items={}, order=[])


@dataclass
class CachedRetentionForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionForecastStore
    entries: dict[str, RetentionForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionForecast]:
        return self.inner.list()


def new_cached_retention_forecast_store(
    inner: MemoryRetentionForecastStore,
    ttl: int,
    clock: Clock,
) -> RetentionForecastStore:
    return CachedRetentionForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionForecastQuery:
    """Selects retention forecasts. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionForecast) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionForecast]) -> list[RetentionForecast]:
        matched: list[RetentionForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_forecasts(
    store: RetentionForecastStore,
    query: RetentionForecastQuery,
) -> list[RetentionForecast]:
    return query.apply(store.list())


@dataclass
class RetentionForecastView:
    """How screens and exports show a retention forecast."""

    code: str
    name: str
    feature_name_text: str
    archived: str
    sample_rate: str
    approved_text: str
    channel: str
    maximum_text: str
    updated_at_text: str
    phone: str
    status_label: str


def to_retention_forecast_view(item: RetentionForecast) -> RetentionForecastView:
    return RetentionForecastView(
        code=truncate(item.code, 64),
        name=item.name,
        feature_name_text=item.feature_name,
        archived=f"{item.archived}",
        sample_rate=format(item.sample_rate, ".2f"),
        approved_text=f"{item.approved}",
        channel=item.channel,
        maximum_text=format(item.maximum, ".2f"),
        updated_at_text=str(item.updated_at),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_retention_forecast_views(items: list[RetentionForecast]) -> list[RetentionForecastView]:
    views: list[RetentionForecastView] = []
    for item in items:
        views.append(to_retention_forecast_view(item))
    return views


def sum_retention_forecast_view(view: RetentionForecastView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_maximum = float(view.maximum_text)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_sample_rate + parsed_maximum + float(parsed_updated_at)


@dataclass
class RetentionForecastReport:
    """Totals of retention forecasts by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_retention_forecast_report(
    title: str,
    items: list[RetentionForecast],
    clock: Clock,
) -> RetentionForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RetentionForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionForecastService:
    """Moves retention forecasts through their life cycle and keeps a journal of what it did."""

    store: RetentionForecastStore
    validator: RetentionForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_retention_forecast_service(store: RetentionForecastStore, clock: Clock) -> RetentionForecastService:
    return RetentionForecastService(
        store=store,
        validator=default_retention_forecast_validator(),
        clock=clock,
        journal=[],
    )


def retention_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_retention_forecast(score: float) -> str:
    """Names the band a retention forecast score falls in."""
    if score < 3.7:
        return "watch"
    if score < 21.4:
        return "elevated"
    if score < 67.3:
        return "low"
    if score < 68.9:
        return "minimal"
    return "critical"


def merge_retention_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
