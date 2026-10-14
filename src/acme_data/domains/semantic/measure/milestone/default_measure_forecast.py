"""Default measure forecasts: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultMeasureForecastStatus(StrEnum):
    """Where a default measure forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultMeasureForecast:
    """One default measure forecast, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    rate: float
    limit: int
    margin: float
    maximum: float
    sample_rate: float
    active: bool
    status: DefaultMeasureForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMeasureForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultMeasureForecastStatus) -> bool:
        match self.status:
            case DefaultMeasureForecastStatus.DRAFT:
                match next_:
                    case DefaultMeasureForecastStatus.CLOSED:
                        return True
                return False
            case DefaultMeasureForecastStatus.PENDING:
                return next_ == DefaultMeasureForecastStatus.SUSPENDED
            case DefaultMeasureForecastStatus.ACTIVE:
                return next_ == DefaultMeasureForecastStatus.SUSPENDED or next_ == DefaultMeasureForecastStatus.CLOSED
            case DefaultMeasureForecastStatus.SUSPENDED:
                match next_:
                    case DefaultMeasureForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultMeasureForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default measure forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_exposure(self) -> float:
        return round(self.maximum + float(self.limit), 2)

    def copy(self) -> DefaultMeasureForecast:
        return DefaultMeasureForecast(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            rate=self.rate,
            limit=self.limit,
            margin=self.margin,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_measure_forecast(code: str, name: str) -> DefaultMeasureForecast:
    """Starts a default measure forecast in status draft."""
    return DefaultMeasureForecast(
        code=code,
        name=name,
        window_days=0,
        rate=0.0,
        limit=0,
        margin=0.0,
        maximum=0.0,
        sample_rate=0.0,
        active=False,
        status=DefaultMeasureForecastStatus.DRAFT,
    )


class DefaultMeasureForecastRule(Protocol):
    """A rule a default measure forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMeasureForecast) -> list[str]: ...


@dataclass
class DefaultMeasureForecastRequiredCodeRule:
    message: str

    def check(self, item: DefaultMeasureForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMeasureForecastRequiredNameRule:
    message: str

    def check(self, item: DefaultMeasureForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMeasureForecastNameLengthRule:
    max_length: int

    def check(self, item: DefaultMeasureForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMeasureForecastValidator:
    """Runs every rule of a default measure forecast."""

    rules: list[DefaultMeasureForecastRule]

    def validate(self, item: DefaultMeasureForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultMeasureForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMeasureForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_measure_forecast_validator() -> DefaultMeasureForecastValidator:
    return DefaultMeasureForecastValidator(
        rules=[DefaultMeasureForecastRequiredCodeRule(message="default measure forecast needs a value"), DefaultMeasureForecastRequiredNameRule(message="default measure forecast needs an entry"), DefaultMeasureForecastNameLengthRule(max_length=120)],
    )


class DefaultMeasureForecastStore(Protocol):
    """Keeps default measure forecasts by code."""

    def find(self, code: str) -> DefaultMeasureForecast | None: ...

    def save(self, item: DefaultMeasureForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMeasureForecast]: ...


@dataclass
class MemoryDefaultMeasureForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMeasureForecast]
    order: list[str]

    def find(self, code: str) -> DefaultMeasureForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMeasureForecast) -> None:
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

    def list(self) -> list[DefaultMeasureForecast]:
        out: list[DefaultMeasureForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_measure_forecast_store() -> DefaultMeasureForecastStore:
    return MemoryDefaultMeasureForecastStore(items={}, order=[])


@dataclass
class CachedDefaultMeasureForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMeasureForecastStore
    entries: dict[str, DefaultMeasureForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMeasureForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMeasureForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMeasureForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMeasureForecast]:
        return self.inner.list()


def new_cached_default_measure_forecast_store(
    inner: MemoryDefaultMeasureForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultMeasureForecastStore:
    return CachedDefaultMeasureForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMeasureForecastQuery:
    """Selects default measure forecasts. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMeasureForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMeasureForecast]) -> list[DefaultMeasureForecast]:
        matched: list[DefaultMeasureForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_measure_forecasts(
    store: DefaultMeasureForecastStore,
    query: DefaultMeasureForecastQuery,
) -> list[DefaultMeasureForecast]:
    return query.apply(store.list())


@dataclass
class DefaultMeasureForecastReport:
    """Totals of default measure forecasts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_default_measure_forecast_report(
    title: str,
    items: list[DefaultMeasureForecast],
    clock: Clock,
) -> DefaultMeasureForecastReport:
    groups: dict[str, list[DefaultMeasureForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultMeasureForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return DefaultMeasureForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_measure_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_measure_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-measure-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
