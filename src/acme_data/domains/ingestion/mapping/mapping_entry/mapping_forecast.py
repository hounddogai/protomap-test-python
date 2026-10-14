"""Mapping forecasts: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_audit.connector_policy import ConnectorPolicy
from acme_data.domains.ingestion.connector.connector_audit.tiered_connector_window import (
    normalize_tiered_connector_window_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingForecastStatus(StrEnum):
    """Where a mapping forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MappingForecast:
    """The record of a mapping forecast and its current status."""

    code: str
    name: str
    tags: list[str]
    pinned: bool
    partition: str
    owner_id: str
    checksum: str
    source: str
    version: int
    status: MappingForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MappingForecastStatus) -> bool:
        match self.status:
            case MappingForecastStatus.PLANNED:
                return next_ == MappingForecastStatus.COMPLETED or next_ == MappingForecastStatus.CANCELLED
            case MappingForecastStatus.SCHEDULED:
                match next_:
                    case MappingForecastStatus.IN_PROGRESS | MappingForecastStatus.CANCELLED:
                        return True
                return False
            case MappingForecastStatus.IN_PROGRESS:
                match next_:
                    case MappingForecastStatus.COMPLETED | MappingForecastStatus.CANCELLED:
                        return True
                return False
            case MappingForecastStatus.COMPLETED:
                match next_:
                    case MappingForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> MappingForecast:
        return MappingForecast(
            code=self.code,
            name=self.name,
            tags=self.tags,
            pinned=self.pinned,
            partition=self.partition,
            owner_id=self.owner_id,
            checksum=self.checksum,
            source=self.source,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_mapping_forecast(code: str, name: str) -> MappingForecast:
    """Starts a mapping forecast in status planned."""
    return MappingForecast(
        code=code,
        name=name,
        tags=[],
        pinned=False,
        partition="",
        owner_id="",
        checksum="",
        source="",
        version=0,
        status=MappingForecastStatus.PLANNED,
    )


class MappingForecastRule(Protocol):
    """A rule a mapping forecast must pass. Check returns its problems, or none."""

    def check(self, item: MappingForecast) -> list[str]: ...


@dataclass
class MappingForecastRequiredPartitionRule:
    message: str

    def check(self, item: MappingForecast) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingForecastAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: MappingForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is expired"]
        return []


@dataclass
class MappingForecastCodeLengthRule:
    max_length: int

    def check(self, item: MappingForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingForecastCodePrefixRule:
    prefix: str

    def check(self, item: MappingForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingForecastNameLengthRule:
    max_length: int

    def check(self, item: MappingForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingForecastValidator:
    """Runs every rule of a mapping forecast."""

    rules: list[MappingForecastRule]

    def validate(self, item: MappingForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_forecast_validator() -> MappingForecastValidator:
    return MappingForecastValidator(
        rules=[MappingForecastRequiredPartitionRule(message="mapping forecast needs an entry"), MappingForecastAllowedChecksumRule(allowed=["regional", "default"]), MappingForecastCodeLengthRule(max_length=16), MappingForecastCodePrefixRule(prefix="X"), MappingForecastNameLengthRule(max_length=3600)],
    )


class MappingForecastStore(Protocol):
    """Keeps mapping forecasts by code."""

    def find(self, code: str) -> MappingForecast | None: ...

    def save(self, item: MappingForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingForecast]: ...


@dataclass
class MemoryMappingForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingForecast]
    order: list[str]

    def find(self, code: str) -> MappingForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingForecast) -> None:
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

    def list(self) -> list[MappingForecast]:
        out: list[MappingForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_forecast_store() -> MappingForecastStore:
    return MemoryMappingForecastStore(items={}, order=[])


@dataclass
class CachedMappingForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingForecastStore
    entries: dict[str, MappingForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingForecast]:
        return self.inner.list()


def new_cached_mapping_forecast_store(
    inner: MemoryMappingForecastStore,
    ttl: int,
    clock: Clock,
) -> MappingForecastStore:
    return CachedMappingForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingForecastQuery:
    """Selects mapping forecasts. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingForecast) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingForecast]) -> list[MappingForecast]:
        matched: list[MappingForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_forecasts(store: MappingForecastStore, query: MappingForecastQuery) -> list[MappingForecast]:
    return query.apply(store.list())


class MappingForecastStep(Protocol):
    """One step of the mapping forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingForecast, value: float) -> float: ...


@dataclass
class MappingForecastVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: MappingForecast, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CapMappingForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceMappingForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: MappingForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MappingForecastEngine:
    """Runs the mapping forecast steps in order and keeps a trace of each."""

    steps: list[MappingForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MappingForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_mapping_forecast_engine() -> MappingForecastEngine:
    return MappingForecastEngine(
        steps=[MappingForecastVersionOffsetAdjuster(weight=1.29), CapMappingForecastAdjuster(cap=5915.0), SourceMappingForecastAdjuster(factors={"north": 0.75, "south": 0.79})],
        trace=[],
        floor=4.3,
        ceiling=14724.3,
    )


@dataclass
class MappingForecastView:
    """How screens and exports show a mapping forecast."""

    code: str
    name_text: str
    pinned: str
    partition_text: str
    owner_id: str
    checksum: str
    source_text: str
    version: str
    status_label: str


def to_mapping_forecast_view(item: MappingForecast) -> MappingForecastView:
    return MappingForecastView(
        code=item.code,
        name_text=truncate(item.name, 80),
        pinned=f"{item.pinned}",
        partition_text=item.partition,
        owner_id=item.owner_id,
        checksum=truncate(item.checksum, 80),
        source_text=item.source,
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_forecast_views(items: list[MappingForecast]) -> list[MappingForecastView]:
    views: list[MappingForecastView] = []
    for item in items:
        views.append(to_mapping_forecast_view(item))
    return views


def sum_mapping_forecast_view(view: MappingForecastView) -> float:
    parsed_version = int(view.version)
    return float(parsed_version)


@dataclass
class MappingForecastReport:
    """Totals of mapping forecasts by source."""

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


def build_mapping_forecast_report(title: str, items: list[MappingForecast], clock: Clock) -> MappingForecastReport:
    groups: dict[str, list[MappingForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return MappingForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingForecastCoordinator:
    """Moves mapping forecasts through their life cycle and keeps a journal of what it did."""

    store: MappingForecastStore
    validator: MappingForecastValidator
    clock: Clock
    journal: list[str]
    engine: MappingForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingForecastStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingForecastStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_mapping_forecast_coordinator(store: MappingForecastStore, clock: Clock) -> MappingForecastCoordinator:
    return MappingForecastCoordinator(
        store=store,
        validator=default_mapping_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_forecast_engine(),
    )


def classify_mapping_forecast(score: float) -> str:
    """Names the band a mapping forecast score falls in."""
    if score < 92.4:
        return "high"
    if score < 95.6:
        return "watch"
    return "elevated"


def probe_mapping_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def mapping_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def mapping_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_connector_policies_for_forecast(items: list[ConnectorPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_mapping_forecasts_from_policy(items: list[ConnectorPolicy]) -> list[MappingForecast]:
    out: list[MappingForecast] = []
    for item in items:
        derived = new_mapping_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_mapping_forecast(item: MappingForecast) -> str:
    return normalize_tiered_connector_window_code(item.code)
