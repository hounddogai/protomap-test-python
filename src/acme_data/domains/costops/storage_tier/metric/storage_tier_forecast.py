"""Storage tier forecasts: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierForecastStatus(StrEnum):
    """Where a storage tier forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StorageTierForecast:
    """A storage tier forecast. Its code is unique within a tenant."""

    code: str
    name: str
    priority: int
    duration_minutes: int
    notes: str
    source: str
    schema_version: int
    expires_at: int
    ceiling: float
    row_count: int
    status: StorageTierForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StorageTierForecastStatus) -> bool:
        match self.status:
            case StorageTierForecastStatus.IDLE:
                match next_:
                    case StorageTierForecastStatus.DRAINING:
                        return True
                return False
            case StorageTierForecastStatus.WARMING:
                return next_ == StorageTierForecastStatus.DRAINING or next_ == StorageTierForecastStatus.STOPPED
            case StorageTierForecastStatus.READY:
                return next_ == StorageTierForecastStatus.STOPPED
            case StorageTierForecastStatus.DRAINING:
                match next_:
                    case StorageTierForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(float(self.expires_at) - float(self.schema_version), 2)

    def copy(self) -> StorageTierForecast:
        return StorageTierForecast(
            code=self.code,
            name=self.name,
            priority=self.priority,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            source=self.source,
            schema_version=self.schema_version,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_storage_tier_forecast(code: str, name: str) -> StorageTierForecast:
    """Starts a storage tier forecast in status idle."""
    return StorageTierForecast(
        code=code,
        name=name,
        priority=0,
        duration_minutes=0,
        notes="",
        source="",
        schema_version=0,
        expires_at=0,
        ceiling=0.0,
        row_count=0,
        status=StorageTierForecastStatus.IDLE,
    )


class StorageTierForecastRule(Protocol):
    """A rule a storage tier forecast must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierForecast) -> list[str]: ...


@dataclass
class StorageTierForecastCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierForecastPriorityRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierForecast) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class StorageTierForecastRequiredNameRule:
    message: str

    def check(self, item: StorageTierForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierForecastRequiredCodeRule:
    message: str

    def check(self, item: StorageTierForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierForecastNameLengthRule:
    max_length: int

    def check(self, item: StorageTierForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierForecastValidator:
    """Runs every rule of a storage tier forecast."""

    rules: list[StorageTierForecastRule]

    def validate(self, item: StorageTierForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_forecast_validator() -> StorageTierForecastValidator:
    return StorageTierForecastValidator(
        rules=[StorageTierForecastCodePrefixRule(prefix="OPS"), StorageTierForecastPriorityRangeRule(min=16, max=120), StorageTierForecastRequiredNameRule(message="storage tier forecast needs this field"), StorageTierForecastRequiredCodeRule(message="storage tier forecast needs this field"), StorageTierForecastNameLengthRule(max_length=16)],
    )


class StorageTierForecastStore(Protocol):
    """Keeps storage tier forecasts by code."""

    def find(self, code: str) -> StorageTierForecast | None: ...

    def save(self, item: StorageTierForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierForecast]: ...


@dataclass
class MemoryStorageTierForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierForecast]
    order: list[str]

    def find(self, code: str) -> StorageTierForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierForecast) -> None:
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

    def list(self) -> list[StorageTierForecast]:
        out: list[StorageTierForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_forecast_store() -> StorageTierForecastStore:
    return MemoryStorageTierForecastStore(items={}, order=[])


@dataclass
class CachedStorageTierForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierForecastStore
    entries: dict[str, StorageTierForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierForecast]:
        return self.inner.list()


def new_cached_storage_tier_forecast_store(
    inner: MemoryStorageTierForecastStore,
    ttl: int,
    clock: Clock,
) -> StorageTierForecastStore:
    return CachedStorageTierForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierForecastQuery:
    """Selects storage tier forecasts. Empty fields match all."""

    source: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierForecast) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierForecast]) -> list[StorageTierForecast]:
        matched: list[StorageTierForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_forecasts(
    store: StorageTierForecastStore,
    query: StorageTierForecastQuery,
) -> list[StorageTierForecast]:
    return query.apply(store.list())


class StorageTierForecastFactor(Protocol):
    """One step of the storage tier forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierForecast, value: float) -> float: ...


@dataclass
class MinimumStorageTierForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceStorageTierForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StorageTierForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStorageTierForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStorageTierForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierForecastEngine:
    """Runs the storage tier forecast steps in order and keeps a trace of each."""

    steps: list[StorageTierForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StorageTierForecast) -> float:
        current = item.effective_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_storage_tier_forecast_engine(flags: Registry) -> StorageTierForecastEngine:
    return StorageTierForecastEngine(
        steps=[MinimumStorageTierForecastAdjuster(minimum=32.5), SourceStorageTierForecastAdjuster(factors={"north": 1.29, "east": 0.93}), RoundingStorageTierForecastAdjuster(step=5.0), FlaggedStorageTierForecastAdjuster(flags=flags, flag="storage-tier-forecast-global", percent=1.1)],
        trace=[],
        floor=2.1,
        ceiling=92486.1,
    )


@dataclass
class StorageTierForecastView:
    """How screens and exports show a storage tier forecast."""

    code: str
    name: str
    priority: str
    duration_minutes_text: str
    notes_text: str
    source: str
    schema_version: str
    expires_at: str
    ceiling: str
    row_count_text: str
    status_label: str


def to_storage_tier_forecast_view(item: StorageTierForecast) -> StorageTierForecastView:
    return StorageTierForecastView(
        code=item.code,
        name=item.name,
        priority=str(item.priority),
        duration_minutes_text=str(item.duration_minutes),
        notes_text=item.notes,
        source=item.source,
        schema_version=str(item.schema_version),
        expires_at=str(item.expires_at),
        ceiling=format(item.ceiling, ".2f"),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_forecast_views(items: list[StorageTierForecast]) -> list[StorageTierForecastView]:
    views: list[StorageTierForecastView] = []
    for item in items:
        views.append(to_storage_tier_forecast_view(item))
    return views


def sum_storage_tier_forecast_view(view: StorageTierForecastView) -> float:
    parsed_priority = int(view.priority)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_priority) + float(parsed_duration_minutes) + float(parsed_schema_version)


@dataclass
class StorageTierForecastReport:
    """Totals of storage tier forecasts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_storage_tier_forecast_report(
    title: str,
    items: list[StorageTierForecast],
    clock: Clock,
) -> StorageTierForecastReport:
    groups: dict[str, list[StorageTierForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return StorageTierForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def storage_tier_forecast_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_storage_tier_forecast_code(code: str) -> str:
    """Puts a storage tier forecast code in its canonical STF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STF-"):
        return clean
    return f"STF-{clean.replace(' ', '-')}"


def storage_tier_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
