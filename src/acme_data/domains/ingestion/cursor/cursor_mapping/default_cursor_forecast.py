"""Default cursor forecasts: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultCursorForecastStatus(StrEnum):
    """Where a default cursor forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultCursorForecast:
    """One default cursor forecast, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    dataset_id: str
    cost: float
    attempts: int
    pinned: bool
    updated_at: int
    status: DefaultCursorForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCursorForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultCursorForecastStatus) -> bool:
        match self.status:
            case DefaultCursorForecastStatus.DRAFT:
                match next_:
                    case DefaultCursorForecastStatus.PENDING | DefaultCursorForecastStatus.SUSPENDED:
                        return True
                return False
            case DefaultCursorForecastStatus.PENDING:
                return next_ == DefaultCursorForecastStatus.ACTIVE or next_ == DefaultCursorForecastStatus.CLOSED
            case DefaultCursorForecastStatus.ACTIVE:
                return next_ == DefaultCursorForecastStatus.SUSPENDED or next_ == DefaultCursorForecastStatus.CLOSED
            case DefaultCursorForecastStatus.SUSPENDED:
                return next_ == DefaultCursorForecastStatus.CLOSED
        return False

    def move_to(self, next_: DefaultCursorForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cursor forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(self.cost * float(self.bytes_scanned), 2)

    def copy(self) -> DefaultCursorForecast:
        return DefaultCursorForecast(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            dataset_id=self.dataset_id,
            cost=self.cost,
            attempts=self.attempts,
            pinned=self.pinned,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_cursor_forecast(code: str, label: str) -> DefaultCursorForecast:
    """Starts a default cursor forecast in status draft."""
    return DefaultCursorForecast(
        code=code,
        label=label,
        bytes_scanned=0,
        dataset_id="",
        cost=0.0,
        attempts=0,
        pinned=False,
        updated_at=0,
        status=DefaultCursorForecastStatus.DRAFT,
    )


class DefaultCursorForecastRule(Protocol):
    """A rule a default cursor forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCursorForecast) -> list[str]: ...


@dataclass
class DefaultCursorForecastPinnedGuardRule:
    limit: int

    def check(self, item: DefaultCursorForecast) -> list[str]:
        if item.pinned and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultCursorForecastRequiredDatasetIdRule:
    message: str

    def check(self, item: DefaultCursorForecast) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorForecastCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCursorForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCursorForecastAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCursorForecast) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCursorForecastRequiredLabelRule:
    message: str

    def check(self, item: DefaultCursorForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorForecastValidator:
    """Runs every rule of a default cursor forecast."""

    rules: list[DefaultCursorForecastRule]

    def validate(self, item: DefaultCursorForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultCursorForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCursorForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cursor_forecast_validator() -> DefaultCursorForecastValidator:
    return DefaultCursorForecastValidator(
        rules=[DefaultCursorForecastPinnedGuardRule(limit=32), DefaultCursorForecastRequiredDatasetIdRule(message="default cursor forecast needs an entry"), DefaultCursorForecastCodePrefixRule(prefix="OPS"), DefaultCursorForecastAttemptsRangeRule(min=32, max=255), DefaultCursorForecastRequiredLabelRule(message="default cursor forecast needs a value")],
    )


class DefaultCursorForecastStore(Protocol):
    """Keeps default cursor forecasts by code."""

    def find(self, code: str) -> DefaultCursorForecast | None: ...

    def save(self, item: DefaultCursorForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCursorForecast]: ...


@dataclass
class MemoryDefaultCursorForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCursorForecast]
    order: list[str]

    def find(self, code: str) -> DefaultCursorForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCursorForecast) -> None:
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

    def list(self) -> list[DefaultCursorForecast]:
        out: list[DefaultCursorForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cursor_forecast_store() -> DefaultCursorForecastStore:
    return MemoryDefaultCursorForecastStore(items={}, order=[])


@dataclass
class CachedDefaultCursorForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCursorForecastStore
    entries: dict[str, DefaultCursorForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCursorForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCursorForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCursorForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCursorForecast]:
        return self.inner.list()


def new_cached_default_cursor_forecast_store(
    inner: MemoryDefaultCursorForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultCursorForecastStore:
    return CachedDefaultCursorForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCursorForecastQuery:
    """Selects default cursor forecasts. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCursorForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCursorForecast]) -> list[DefaultCursorForecast]:
        matched: list[DefaultCursorForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cursor_forecasts(
    store: DefaultCursorForecastStore,
    query: DefaultCursorForecastQuery,
) -> list[DefaultCursorForecast]:
    return query.apply(store.list())


class DefaultCursorForecastStep(Protocol):
    """One step of the default cursor forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCursorForecast, value: float) -> float: ...


@dataclass
class FlaggedDefaultCursorForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCursorForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCursorForecastUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: DefaultCursorForecast, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class MinimumDefaultCursorForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCursorForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDefaultCursorForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultCursorForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultCursorForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCursorForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCursorForecastEngine:
    """Runs the default cursor forecast steps in order and keeps a trace of each."""

    steps: list[DefaultCursorForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultCursorForecast) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultCursorForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_cursor_forecast_engine(flags: Registry) -> DefaultCursorForecastEngine:
    return DefaultCursorForecastEngine(
        steps=[FlaggedDefaultCursorForecastAdjuster(flags=flags, flag="default-cursor-forecast-legacy", percent=-8.1), DefaultCursorForecastUpdatedAtOffsetAdjuster(weight=1.33), MinimumDefaultCursorForecastAdjuster(minimum=29.0), TieredDefaultCursorForecastAdjuster(bounds=[3574.0, 3904.0, 6761.0], rates=[0.93, 0.97, 1.0]), PercentDefaultCursorForecastAdjuster(percent=0.1)],
        trace=[],
        floor=2.7,
        ceiling=88967.8,
    )


@dataclass
class DefaultCursorForecastReport:
    """Totals of default cursor forecasts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_cursor_forecast_report(
    title: str,
    items: list[DefaultCursorForecast],
    clock: Clock,
) -> DefaultCursorForecastReport:
    groups: dict[str, list[DefaultCursorForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultCursorForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return DefaultCursorForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultCursorForecastDesk:
    """Moves default cursor forecasts through their life cycle and keeps a journal of what it did."""

    store: DefaultCursorForecastStore
    validator: DefaultCursorForecastValidator
    clock: Clock
    journal: list[str]
    engine: DefaultCursorForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCursorForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCursorForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor forecast {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_default_cursor_forecast_desk(
    store: DefaultCursorForecastStore,
    clock: Clock,
    flags: Registry,
) -> DefaultCursorForecastDesk:
    return DefaultCursorForecastDesk(
        store=store,
        validator=default_default_cursor_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_default_cursor_forecast_engine(flags),
    )


def classify_default_cursor_forecast(score: float) -> str:
    """Names the band a default cursor forecast score falls in."""
    if score < 64.9:
        return "low"
    if score < 99.0:
        return "critical"
    return "high"


def merge_default_cursor_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_cursor_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 233.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 233.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_cursor_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
