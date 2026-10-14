"""Connector forecasts: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorForecastStatus(StrEnum):
    """Where a connector forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConnectorForecast:
    """A connector forecast as the connector team keeps it."""

    code: str
    title: str
    locale: str
    currency: str
    updated_at: int
    score: float
    status: ConnectorForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConnectorForecastStatus) -> bool:
        match self.status:
            case ConnectorForecastStatus.DRAFT:
                match next_:
                    case ConnectorForecastStatus.SUSPENDED:
                        return True
                return False
            case ConnectorForecastStatus.PENDING:
                return next_ == ConnectorForecastStatus.CLOSED
            case ConnectorForecastStatus.ACTIVE:
                match next_:
                    case ConnectorForecastStatus.SUSPENDED:
                        return True
                return False
            case ConnectorForecastStatus.SUSPENDED:
                match next_:
                    case ConnectorForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'connector forecast'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.updated_at) + self.score, 2)

    def copy(self) -> ConnectorForecast:
        return ConnectorForecast(
            code=self.code,
            title=self.title,
            locale=self.locale,
            currency=self.currency,
            updated_at=self.updated_at,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_connector_forecast(code: str, title: str) -> ConnectorForecast:
    """Starts a connector forecast in status draft."""
    return ConnectorForecast(
        code=code,
        title=title,
        locale="",
        currency="",
        updated_at=0,
        score=0.0,
        status=ConnectorForecastStatus.DRAFT,
    )


class ConnectorForecastRule(Protocol):
    """A rule a connector forecast must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorForecast) -> list[str]: ...


@dataclass
class ConnectorForecastCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorForecastRequiredLocaleRule:
    message: str

    def check(self, item: ConnectorForecast) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorForecastCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorForecastAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ConnectorForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is too long"]
        return []


@dataclass
class ConnectorForecastScoreRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorForecast) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorForecastValidator:
    """Runs every rule of a connector forecast."""

    rules: list[ConnectorForecastRule]

    def validate(self, item: ConnectorForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_forecast_validator() -> ConnectorForecastValidator:
    return ConnectorForecastValidator(
        rules=[ConnectorForecastCodePrefixRule(prefix="ACM"), ConnectorForecastRequiredLocaleRule(message="connector forecast needs a value"), ConnectorForecastCodeLengthRule(max_length=86400), ConnectorForecastAllowedCurrencyRule(allowed=[]), ConnectorForecastScoreRangeRule(min=0.9, max=1380.2)],
    )


class ConnectorForecastStore(Protocol):
    """Keeps connector forecasts by code."""

    def find(self, code: str) -> ConnectorForecast | None: ...

    def save(self, item: ConnectorForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorForecast]: ...


@dataclass
class MemoryConnectorForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorForecast]
    order: list[str]

    def find(self, code: str) -> ConnectorForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorForecast) -> None:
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

    def list(self) -> list[ConnectorForecast]:
        out: list[ConnectorForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_forecast_store() -> ConnectorForecastStore:
    return MemoryConnectorForecastStore(items={}, order=[])


@dataclass
class CachedConnectorForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorForecastStore
    entries: dict[str, ConnectorForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorForecast]:
        return self.inner.list()


def new_cached_connector_forecast_store(
    inner: MemoryConnectorForecastStore,
    ttl: int,
    clock: Clock,
) -> ConnectorForecastStore:
    return CachedConnectorForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorForecastQuery:
    """Selects connector forecasts. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorForecast) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorForecast]) -> list[ConnectorForecast]:
        matched: list[ConnectorForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_forecasts(
    store: ConnectorForecastStore,
    query: ConnectorForecastQuery,
) -> list[ConnectorForecast]:
    return query.apply(store.list())


@dataclass
class ConnectorForecastReport:
    """Totals of connector forecasts by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_connector_forecast_report(
    title: str,
    items: list[ConnectorForecast],
    clock: Clock,
) -> ConnectorForecastReport:
    groups: dict[str, list[ConnectorForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ConnectorForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorForecastManager:
    """Moves connector forecasts through their life cycle and keeps a journal of what it did."""

    store: ConnectorForecastStore
    validator: ConnectorForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_connector_forecast_manager(store: ConnectorForecastStore, clock: Clock) -> ConnectorForecastManager:
    return ConnectorForecastManager(
        store=store,
        validator=default_connector_forecast_validator(),
        clock=clock,
        journal=[],
    )


def merge_connector_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def connector_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_connector_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def connector_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
