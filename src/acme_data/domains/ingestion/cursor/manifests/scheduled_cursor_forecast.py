"""Scheduled cursor forecasts: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.lenient_mapping_claim.legacy_mapping_claim import LegacyMappingClaim
from acme_data.domains.ingestion.mapping.lenient_mapping_claim.pending_mapping_exception import (
    pending_mapping_exception_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCursorForecastStatus(StrEnum):
    """Where a scheduled cursor forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledCursorForecast:
    """One scheduled cursor forecast, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    checksum: str
    column: str
    null_ratio: float
    minimum: float
    cost: float
    version: int
    duration_minutes: int
    status: ScheduledCursorForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCursorForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCursorForecastStatus) -> bool:
        match self.status:
            case ScheduledCursorForecastStatus.PLANNED:
                match next_:
                    case ScheduledCursorForecastStatus.COMPLETED:
                        return True
                return False
            case ScheduledCursorForecastStatus.SCHEDULED:
                return next_ == ScheduledCursorForecastStatus.CANCELLED
            case ScheduledCursorForecastStatus.IN_PROGRESS:
                match next_:
                    case ScheduledCursorForecastStatus.COMPLETED:
                        return True
                return False
            case ScheduledCursorForecastStatus.COMPLETED:
                return next_ == ScheduledCursorForecastStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledCursorForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cursor forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.retries) + self.minimum, 2)

    def copy(self) -> ScheduledCursorForecast:
        return ScheduledCursorForecast(
            code=self.code,
            title=self.title,
            retries=self.retries,
            checksum=self.checksum,
            column=self.column,
            null_ratio=self.null_ratio,
            minimum=self.minimum,
            cost=self.cost,
            version=self.version,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_cursor_forecast(code: str, title: str) -> ScheduledCursorForecast:
    """Starts a scheduled cursor forecast in status planned."""
    return ScheduledCursorForecast(
        code=code,
        title=title,
        retries=0,
        checksum="",
        column="",
        null_ratio=0.0,
        minimum=0.0,
        cost=0.0,
        version=0,
        duration_minutes=0,
        status=ScheduledCursorForecastStatus.PLANNED,
    )


class ScheduledCursorForecastRule(Protocol):
    """A rule a scheduled cursor forecast must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCursorForecast) -> list[str]: ...


@dataclass
class ScheduledCursorForecastChecksumLengthRule:
    max_length: int

    def check(self, item: ScheduledCursorForecast) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCursorForecastNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCursorForecast) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCursorForecastRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledCursorForecast) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCursorForecastRequiredCodeRule:
    message: str

    def check(self, item: ScheduledCursorForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCursorForecastRequiredTitleRule:
    message: str

    def check(self, item: ScheduledCursorForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCursorForecastValidator:
    """Runs every rule of a scheduled cursor forecast."""

    rules: list[ScheduledCursorForecastRule]

    def validate(self, item: ScheduledCursorForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCursorForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCursorForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cursor_forecast_validator() -> ScheduledCursorForecastValidator:
    return ScheduledCursorForecastValidator(
        rules=[ScheduledCursorForecastChecksumLengthRule(max_length=1000), ScheduledCursorForecastNullRatioRangeRule(min=7.0, max=1846.2), ScheduledCursorForecastRequiredChecksumRule(message="scheduled cursor forecast needs a value"), ScheduledCursorForecastRequiredCodeRule(message="scheduled cursor forecast needs an entry"), ScheduledCursorForecastRequiredTitleRule(message="scheduled cursor forecast needs this field")],
    )


class ScheduledCursorForecastStore(Protocol):
    """Keeps scheduled cursor forecasts by code."""

    def find(self, code: str) -> ScheduledCursorForecast | None: ...

    def save(self, item: ScheduledCursorForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCursorForecast]: ...


@dataclass
class MemoryScheduledCursorForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCursorForecast]
    order: list[str]

    def find(self, code: str) -> ScheduledCursorForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCursorForecast) -> None:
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

    def list(self) -> list[ScheduledCursorForecast]:
        out: list[ScheduledCursorForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cursor_forecast_store() -> ScheduledCursorForecastStore:
    return MemoryScheduledCursorForecastStore(items={}, order=[])


@dataclass
class CachedScheduledCursorForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCursorForecastStore
    entries: dict[str, ScheduledCursorForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCursorForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCursorForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCursorForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCursorForecast]:
        return self.inner.list()


def new_cached_scheduled_cursor_forecast_store(
    inner: MemoryScheduledCursorForecastStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCursorForecastStore:
    return CachedScheduledCursorForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCursorForecastQuery:
    """Selects scheduled cursor forecasts. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCursorForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCursorForecast]) -> list[ScheduledCursorForecast]:
        matched: list[ScheduledCursorForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cursor_forecasts(
    store: ScheduledCursorForecastStore,
    query: ScheduledCursorForecastQuery,
) -> list[ScheduledCursorForecast]:
    return query.apply(store.list())


class ScheduledCursorForecastFactor(Protocol):
    """One step of the scheduled cursor forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCursorForecast, value: float) -> float: ...


@dataclass
class RoundingScheduledCursorForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledCursorForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledCursorForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCursorForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledCursorForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledCursorForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledCursorForecastEngine:
    """Runs the scheduled cursor forecast steps in order and keeps a trace of each."""

    steps: list[ScheduledCursorForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledCursorForecast) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledCursorForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_cursor_forecast_engine(flags: Registry) -> ScheduledCursorForecastEngine:
    return ScheduledCursorForecastEngine(
        steps=[RoundingScheduledCursorForecastAdjuster(step=0.25), FlaggedScheduledCursorForecastAdjuster(flags=flags, flag="scheduled-cursor-forecast-global", percent=-7.5), MinimumScheduledCursorForecastAdjuster(minimum=1.4)],
        trace=[],
        floor=2.8,
        ceiling=36882.2,
    )


@dataclass
class ScheduledCursorForecastView:
    """How screens and exports show a scheduled cursor forecast."""

    code: str
    title: str
    retries: str
    checksum: str
    column: str
    null_ratio: str
    minimum: str
    cost: str
    version_text: str
    duration_minutes: str
    status_label: str


def to_scheduled_cursor_forecast_view(item: ScheduledCursorForecast) -> ScheduledCursorForecastView:
    return ScheduledCursorForecastView(
        code=item.code,
        title=item.title,
        retries=str(item.retries),
        checksum=item.checksum,
        column=item.column,
        null_ratio=format(item.null_ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        cost=format(item.cost, ".2f"),
        version_text=str(item.version),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cursor_forecast_views(items: list[ScheduledCursorForecast]) -> list[ScheduledCursorForecastView]:
    views: list[ScheduledCursorForecastView] = []
    for item in items:
        views.append(to_scheduled_cursor_forecast_view(item))
    return views


def sum_scheduled_cursor_forecast_view(view: ScheduledCursorForecastView) -> float:
    parsed_retries = int(view.retries)
    parsed_null_ratio = float(view.null_ratio)
    parsed_minimum = float(view.minimum)
    return float(parsed_retries) + parsed_null_ratio + parsed_minimum


@dataclass
class ScheduledCursorForecastReport:
    """Totals of scheduled cursor forecasts by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_cursor_forecast_report(
    title: str,
    items: list[ScheduledCursorForecast],
    clock: Clock,
) -> ScheduledCursorForecastReport:
    groups: dict[str, list[ScheduledCursorForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCursorForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ScheduledCursorForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_scheduled_cursor_forecast_code(code: str) -> str:
    """Puts a scheduled cursor forecast code in its canonical SCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCF-"):
        return clean
    return f"SCF-{clean.replace(' ', '-')}"


def probe_scheduled_cursor_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cursor-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_mapping_claims_for_forecast(items: list[LegacyMappingClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_cursor_forecasts_from_claim(items: list[LegacyMappingClaim]) -> list[ScheduledCursorForecast]:
    out: list[ScheduledCursorForecast] = []
    for item in items:
        derived = new_scheduled_cursor_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_scheduled_cursor_forecast(item: ScheduledCursorForecast) -> float:
    return pending_mapping_exception_weight(9, True)
