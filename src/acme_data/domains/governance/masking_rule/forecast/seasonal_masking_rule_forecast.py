"""Seasonal masking rule forecasts: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalMaskingRuleForecastStatus(StrEnum):
    """Where a seasonal masking rule forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalMaskingRuleForecast:
    """A seasonal masking rule forecast. Its code is unique within a tenant."""

    code: str
    title: str
    partition: str
    sequence: int
    duration_minutes: int
    version: int
    visible: bool
    unit: str
    name: str
    row_count: int
    bytes_scanned: int
    status: SeasonalMaskingRuleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMaskingRuleForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMaskingRuleForecastStatus) -> bool:
        match self.status:
            case SeasonalMaskingRuleForecastStatus.IDLE:
                match next_:
                    case SeasonalMaskingRuleForecastStatus.WARMING | SeasonalMaskingRuleForecastStatus.DRAINING:
                        return True
                return False
            case SeasonalMaskingRuleForecastStatus.WARMING:
                match next_:
                    case SeasonalMaskingRuleForecastStatus.STOPPED:
                        return True
                return False
            case SeasonalMaskingRuleForecastStatus.READY:
                match next_:
                    case SeasonalMaskingRuleForecastStatus.DRAINING | SeasonalMaskingRuleForecastStatus.STOPPED:
                        return True
                return False
            case SeasonalMaskingRuleForecastStatus.DRAINING:
                return next_ == SeasonalMaskingRuleForecastStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalMaskingRuleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal masking rule forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(float(self.duration_minutes) * float(self.bytes_scanned), 2)

    def copy(self) -> SeasonalMaskingRuleForecast:
        return SeasonalMaskingRuleForecast(
            code=self.code,
            title=self.title,
            partition=self.partition,
            sequence=self.sequence,
            duration_minutes=self.duration_minutes,
            version=self.version,
            visible=self.visible,
            unit=self.unit,
            name=self.name,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_masking_rule_forecast(code: str, title: str) -> SeasonalMaskingRuleForecast:
    """Starts a seasonal masking rule forecast in status idle."""
    return SeasonalMaskingRuleForecast(
        code=code,
        title=title,
        partition="",
        sequence=0,
        duration_minutes=0,
        version=0,
        visible=False,
        unit="",
        name="",
        row_count=0,
        bytes_scanned=0,
        status=SeasonalMaskingRuleForecastStatus.IDLE,
    )


class SeasonalMaskingRuleForecastRule(Protocol):
    """A rule a seasonal masking rule forecast must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMaskingRuleForecast) -> list[str]: ...


@dataclass
class SeasonalMaskingRuleForecastDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMaskingRuleForecast) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMaskingRuleForecastVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMaskingRuleForecast) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMaskingRuleForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMaskingRuleForecast) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMaskingRuleForecastRequiredTitleRule:
    message: str

    def check(self, item: SeasonalMaskingRuleForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMaskingRuleForecastRequiredCodeRule:
    message: str

    def check(self, item: SeasonalMaskingRuleForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMaskingRuleForecastVisibleGuardRule:
    limit: int

    def check(self, item: SeasonalMaskingRuleForecast) -> list[str]:
        if item.visible and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while visible"]
        return []


@dataclass
class SeasonalMaskingRuleForecastValidator:
    """Runs every rule of a seasonal masking rule forecast."""

    rules: list[SeasonalMaskingRuleForecastRule]

    def validate(self, item: SeasonalMaskingRuleForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMaskingRuleForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMaskingRuleForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_masking_rule_forecast_validator() -> SeasonalMaskingRuleForecastValidator:
    return SeasonalMaskingRuleForecastValidator(
        rules=[SeasonalMaskingRuleForecastDurationMinutesRangeRule(min=255, max=1000), SeasonalMaskingRuleForecastVersionRangeRule(min=16, max=64), SeasonalMaskingRuleForecastRowCountRangeRule(min=80, max=120), SeasonalMaskingRuleForecastRequiredTitleRule(message="seasonal masking rule forecast needs an entry"), SeasonalMaskingRuleForecastRequiredCodeRule(message="seasonal masking rule forecast needs this field"), SeasonalMaskingRuleForecastVisibleGuardRule(limit=64)],
    )


class SeasonalMaskingRuleForecastStore(Protocol):
    """Keeps seasonal masking rule forecasts by code."""

    def find(self, code: str) -> SeasonalMaskingRuleForecast | None: ...

    def save(self, item: SeasonalMaskingRuleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMaskingRuleForecast]: ...


@dataclass
class MemorySeasonalMaskingRuleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMaskingRuleForecast]
    order: list[str]

    def find(self, code: str) -> SeasonalMaskingRuleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMaskingRuleForecast) -> None:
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

    def list(self) -> list[SeasonalMaskingRuleForecast]:
        out: list[SeasonalMaskingRuleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_masking_rule_forecast_store() -> SeasonalMaskingRuleForecastStore:
    return MemorySeasonalMaskingRuleForecastStore(items={}, order=[])


@dataclass
class CachedSeasonalMaskingRuleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMaskingRuleForecastStore
    entries: dict[str, SeasonalMaskingRuleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMaskingRuleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMaskingRuleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMaskingRuleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMaskingRuleForecast]:
        return self.inner.list()


def new_cached_seasonal_masking_rule_forecast_store(
    inner: MemorySeasonalMaskingRuleForecastStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMaskingRuleForecastStore:
    return CachedSeasonalMaskingRuleForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMaskingRuleForecastQuery:
    """Selects seasonal masking rule forecasts. Empty fields match all."""

    unit: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMaskingRuleForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMaskingRuleForecast]) -> list[SeasonalMaskingRuleForecast]:
        matched: list[SeasonalMaskingRuleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_masking_rule_forecasts(
    store: SeasonalMaskingRuleForecastStore,
    query: SeasonalMaskingRuleForecastQuery,
) -> list[SeasonalMaskingRuleForecast]:
    return query.apply(store.list())


class SeasonalMaskingRuleForecastAdjuster(Protocol):
    """One step of the seasonal masking rule forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMaskingRuleForecast, value: float) -> float: ...


@dataclass
class UnitSeasonalMaskingRuleForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: SeasonalMaskingRuleForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalMaskingRuleForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalMaskingRuleForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalMaskingRuleForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalMaskingRuleForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalMaskingRuleForecastEngine:
    """Runs the seasonal masking rule forecast steps in order and keeps a trace of each."""

    steps: list[SeasonalMaskingRuleForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalMaskingRuleForecast) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalMaskingRuleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_masking_rule_forecast_engine() -> SeasonalMaskingRuleForecastEngine:
    return SeasonalMaskingRuleForecastEngine(
        steps=[UnitSeasonalMaskingRuleForecastAdjuster(factors={"east": 1.27}), TieredSeasonalMaskingRuleForecastAdjuster(bounds=[4510.0, 8791.0], rates=[1.1, 1.15]), CapSeasonalMaskingRuleForecastAdjuster(cap=4804.0)],
        trace=[],
        floor=0.8,
        ceiling=49709.1,
    )


@dataclass
class SeasonalMaskingRuleForecastView:
    """How screens and exports show a seasonal masking rule forecast."""

    code: str
    title_text: str
    partition_text: str
    sequence: str
    duration_minutes: str
    version: str
    visible: str
    unit: str
    name_text: str
    row_count: str
    bytes_scanned_text: str
    status_label: str


def to_seasonal_masking_rule_forecast_view(item: SeasonalMaskingRuleForecast) -> SeasonalMaskingRuleForecastView:
    return SeasonalMaskingRuleForecastView(
        code=item.code,
        title_text=item.title,
        partition_text=item.partition,
        sequence=str(item.sequence),
        duration_minutes=str(item.duration_minutes),
        version=str(item.version),
        visible=f"{item.visible}",
        unit=item.unit,
        name_text=item.name,
        row_count=str(item.row_count),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_masking_rule_forecast_views(
    items: list[SeasonalMaskingRuleForecast],
) -> list[SeasonalMaskingRuleForecastView]:
    views: list[SeasonalMaskingRuleForecastView] = []
    for item in items:
        views.append(to_seasonal_masking_rule_forecast_view(item))
    return views


def sum_seasonal_masking_rule_forecast_view(view: SeasonalMaskingRuleForecastView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_version = int(view.version)
    return float(parsed_sequence) + float(parsed_duration_minutes) + float(parsed_version)


@dataclass
class SeasonalMaskingRuleForecastReport:
    """Totals of seasonal masking rule forecasts by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_seasonal_masking_rule_forecast_report(
    title: str,
    items: list[SeasonalMaskingRuleForecast],
    clock: Clock,
) -> SeasonalMaskingRuleForecastReport:
    groups: dict[str, list[SeasonalMaskingRuleForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalMaskingRuleForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return SeasonalMaskingRuleForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalMaskingRuleForecastWorkflow:
    """Moves seasonal masking rule forecasts through their life cycle and keeps a journal of what it did."""

    store: SeasonalMaskingRuleForecastStore
    validator: SeasonalMaskingRuleForecastValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalMaskingRuleForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal masking rule forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalMaskingRuleForecastStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal masking rule forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalMaskingRuleForecastStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal masking rule forecast {code} not found")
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


def new_seasonal_masking_rule_forecast_workflow(
    store: SeasonalMaskingRuleForecastStore,
    clock: Clock,
) -> SeasonalMaskingRuleForecastWorkflow:
    return SeasonalMaskingRuleForecastWorkflow(
        store=store,
        validator=default_seasonal_masking_rule_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_masking_rule_forecast_engine(),
    )


def seasonal_masking_rule_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_seasonal_masking_rule_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_seasonal_masking_rule_forecast_code(code: str) -> str:
    """Puts a seasonal masking rule forecast code in its canonical SMRF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMRF-"):
        return clean
    return f"SMRF-{clean.replace(' ', '-')}"
