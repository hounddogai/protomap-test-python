"""Cache entry forecasts: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryForecastStatus(StrEnum):
    """Where a cache entry forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CacheEntryForecast:
    """The record of a cache entry forecast and its current status."""

    code: str
    name: str
    tags: list[str]
    summary: str
    schema_version: int
    owner_team: str
    job_id: str
    status: CacheEntryForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryForecastStatus) -> bool:
        match self.status:
            case CacheEntryForecastStatus.DRAFT:
                match next_:
                    case CacheEntryForecastStatus.SUSPENDED:
                        return True
                return False
            case CacheEntryForecastStatus.PENDING:
                match next_:
                    case CacheEntryForecastStatus.ACTIVE:
                        return True
                return False
            case CacheEntryForecastStatus.ACTIVE:
                match next_:
                    case CacheEntryForecastStatus.CLOSED:
                        return True
                return False
            case CacheEntryForecastStatus.SUSPENDED:
                match next_:
                    case CacheEntryForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'cache entry forecast'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> CacheEntryForecast:
        return CacheEntryForecast(
            code=self.code,
            name=self.name,
            tags=self.tags,
            summary=self.summary,
            schema_version=self.schema_version,
            owner_team=self.owner_team,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_cache_entry_forecast(code: str, name: str) -> CacheEntryForecast:
    """Starts a cache entry forecast in status draft."""
    return CacheEntryForecast(
        code=code,
        name=name,
        tags=[],
        summary="",
        schema_version=0,
        owner_team="",
        job_id="",
        status=CacheEntryForecastStatus.DRAFT,
    )


class CacheEntryForecastRule(Protocol):
    """A rule a cache entry forecast must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryForecast) -> list[str]: ...


@dataclass
class CacheEntryForecastRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryForecastOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CacheEntryForecast) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryForecastCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryForecastValidator:
    """Runs every rule of a cache entry forecast."""

    rules: list[CacheEntryForecastRule]

    def validate(self, item: CacheEntryForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_forecast_validator() -> CacheEntryForecastValidator:
    return CacheEntryForecastValidator(
        rules=[CacheEntryForecastRequiredCodeRule(message="cache entry forecast needs a value"), CacheEntryForecastOwnerTeamLengthRule(max_length=1000), CacheEntryForecastCodePrefixRule(prefix="OPS")],
    )


class CacheEntryForecastStore(Protocol):
    """Keeps cache entry forecasts by code."""

    def find(self, code: str) -> CacheEntryForecast | None: ...

    def save(self, item: CacheEntryForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryForecast]: ...


@dataclass
class MemoryCacheEntryForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryForecast]
    order: list[str]

    def find(self, code: str) -> CacheEntryForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryForecast) -> None:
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

    def list(self) -> list[CacheEntryForecast]:
        out: list[CacheEntryForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_forecast_store() -> CacheEntryForecastStore:
    return MemoryCacheEntryForecastStore(items={}, order=[])


@dataclass
class CachedCacheEntryForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryForecastStore
    entries: dict[str, CacheEntryForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryForecast]:
        return self.inner.list()


def new_cached_cache_entry_forecast_store(
    inner: MemoryCacheEntryForecastStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryForecastStore:
    return CachedCacheEntryForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryForecastQuery:
    """Selects cache entry forecasts. Empty fields match all."""

    owner_team: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryForecast) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryForecast]) -> list[CacheEntryForecast]:
        matched: list[CacheEntryForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_forecasts(
    store: CacheEntryForecastStore,
    query: CacheEntryForecastQuery,
) -> list[CacheEntryForecast]:
    return query.apply(store.list())


class CacheEntryForecastFactor(Protocol):
    """One step of the cache entry forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryForecast, value: float) -> float: ...


@dataclass
class CacheEntryForecastSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: CacheEntryForecast, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class RoundingCacheEntryForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCacheEntryForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCacheEntryForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryForecastEngine:
    """Runs the cache entry forecast steps in order and keeps a trace of each."""

    steps: list[CacheEntryForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_forecast_engine(flags: Registry) -> CacheEntryForecastEngine:
    return CacheEntryForecastEngine(
        steps=[CacheEntryForecastSchemaVersionOffsetAdjuster(weight=0.1), RoundingCacheEntryForecastAdjuster(step=0.05), FlaggedCacheEntryForecastAdjuster(flags=flags, flag="cache-entry-forecast-fallback", percent=0.7), PercentCacheEntryForecastAdjuster(percent=-24.7)],
        trace=[],
        floor=4.5,
        ceiling=45464.4,
    )


@dataclass
class CacheEntryForecastView:
    """How screens and exports show a cache entry forecast."""

    code: str
    name_text: str
    summary: str
    schema_version_text: str
    owner_team: str
    job_id: str
    status_label: str


def to_cache_entry_forecast_view(item: CacheEntryForecast) -> CacheEntryForecastView:
    return CacheEntryForecastView(
        code=item.code,
        name_text=item.name,
        summary=truncate(item.summary, 40),
        schema_version_text=str(item.schema_version),
        owner_team=truncate(item.owner_team, 40),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_forecast_views(items: list[CacheEntryForecast]) -> list[CacheEntryForecastView]:
    views: list[CacheEntryForecastView] = []
    for item in items:
        views.append(to_cache_entry_forecast_view(item))
    return views


def sum_cache_entry_forecast_view(view: CacheEntryForecastView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_schema_version)


@dataclass
class CacheEntryForecastReport:
    """Totals of cache entry forecasts by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_cache_entry_forecast_report(
    title: str,
    items: list[CacheEntryForecast],
    clock: Clock,
) -> CacheEntryForecastReport:
    groups: dict[str, list[CacheEntryForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CacheEntryForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cache_entry_forecast_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_cache_entry_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
