"""Measure forecasts: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureForecastStatus(StrEnum):
    """Where a measure forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MeasureForecast:
    """A measure forecast as the measure team keeps it."""

    code: str
    name: str
    cost: float
    sequence: int
    quantity: int
    contact_email: str
    visible: bool
    row_count: int
    attributes: dict[str, str]
    checksum: str
    status: MeasureForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MeasureForecastStatus) -> bool:
        match self.status:
            case MeasureForecastStatus.OPEN:
                return next_ == MeasureForecastStatus.IN_REVIEW or next_ == MeasureForecastStatus.ARCHIVED
            case MeasureForecastStatus.IN_REVIEW:
                match next_:
                    case MeasureForecastStatus.REOPENED:
                        return True
                return False
            case MeasureForecastStatus.RESOLVED:
                match next_:
                    case MeasureForecastStatus.REOPENED | MeasureForecastStatus.ARCHIVED:
                        return True
                return False
            case MeasureForecastStatus.REOPENED:
                match next_:
                    case MeasureForecastStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.quantity) * self.cost, 2)

    def copy(self) -> MeasureForecast:
        return MeasureForecast(
            code=self.code,
            name=self.name,
            cost=self.cost,
            sequence=self.sequence,
            quantity=self.quantity,
            contact_email=self.contact_email,
            visible=self.visible,
            row_count=self.row_count,
            attributes=self.attributes,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_measure_forecast(code: str, name: str) -> MeasureForecast:
    """Starts a measure forecast in status open."""
    return MeasureForecast(
        code=code,
        name=name,
        cost=0.0,
        sequence=0,
        quantity=0,
        contact_email="",
        visible=False,
        row_count=0,
        attributes={},
        checksum="",
        status=MeasureForecastStatus.OPEN,
    )


class MeasureForecastRule(Protocol):
    """A rule a measure forecast must pass. Check returns its problems, or none."""

    def check(self, item: MeasureForecast) -> list[str]: ...


@dataclass
class MeasureForecastChecksumLengthRule:
    max_length: int

    def check(self, item: MeasureForecast) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureForecastRequiredNameRule:
    message: str

    def check(self, item: MeasureForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureForecastRequiredChecksumRule:
    message: str

    def check(self, item: MeasureForecast) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureForecastContactEmailLengthRule:
    max_length: int

    def check(self, item: MeasureForecast) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: MeasureForecast) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureForecastValidator:
    """Runs every rule of a measure forecast."""

    rules: list[MeasureForecastRule]

    def validate(self, item: MeasureForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_forecast_validator() -> MeasureForecastValidator:
    return MeasureForecastValidator(
        rules=[MeasureForecastChecksumLengthRule(max_length=32), MeasureForecastRequiredNameRule(message="measure forecast needs a value"), MeasureForecastRequiredChecksumRule(message="measure forecast needs an entry"), MeasureForecastContactEmailLengthRule(max_length=32), MeasureForecastRowCountRangeRule(min=80, max=86400)],
    )


class MeasureForecastStore(Protocol):
    """Keeps measure forecasts by code."""

    def find(self, code: str) -> MeasureForecast | None: ...

    def save(self, item: MeasureForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureForecast]: ...


@dataclass
class MemoryMeasureForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureForecast]
    order: list[str]

    def find(self, code: str) -> MeasureForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureForecast) -> None:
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

    def list(self) -> list[MeasureForecast]:
        out: list[MeasureForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_forecast_store() -> MeasureForecastStore:
    return MemoryMeasureForecastStore(items={}, order=[])


@dataclass
class CachedMeasureForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureForecastStore
    entries: dict[str, MeasureForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureForecast]:
        return self.inner.list()


def new_cached_measure_forecast_store(
    inner: MemoryMeasureForecastStore,
    ttl: int,
    clock: Clock,
) -> MeasureForecastStore:
    return CachedMeasureForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureForecastQuery:
    """Selects measure forecasts. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureForecast]) -> list[MeasureForecast]:
        matched: list[MeasureForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_forecasts(store: MeasureForecastStore, query: MeasureForecastQuery) -> list[MeasureForecast]:
    return query.apply(store.list())


@dataclass
class MeasureForecastReport:
    """Totals of measure forecasts by name."""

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


def build_measure_forecast_report(title: str, items: list[MeasureForecast], clock: Clock) -> MeasureForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return MeasureForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_measure_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49145.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49145.0:
            break
        spent += amount
        accepted += 1
    return accepted


def measure_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def measure_forecast_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
