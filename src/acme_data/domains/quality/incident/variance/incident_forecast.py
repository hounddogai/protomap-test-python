"""Incident forecasts: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentForecastStatus(StrEnum):
    """Where a incident forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IncidentForecast:
    """A incident forecast. Its code is unique within a tenant."""

    code: str
    label: str
    capacity: int
    margin: float
    partition: str
    status: IncidentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentForecastStatus) -> bool:
        match self.status:
            case IncidentForecastStatus.CREATED:
                match next_:
                    case IncidentForecastStatus.PUBLISHED:
                        return True
                return False
            case IncidentForecastStatus.VALIDATED:
                return next_ == IncidentForecastStatus.PUBLISHED or next_ == IncidentForecastStatus.RETIRED
            case IncidentForecastStatus.PUBLISHED:
                match next_:
                    case IncidentForecastStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(float(self.capacity) + self.margin, 2)

    def copy(self) -> IncidentForecast:
        return IncidentForecast(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            margin=self.margin,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_forecast(code: str, label: str) -> IncidentForecast:
    """Starts a incident forecast in status created."""
    return IncidentForecast(
        code=code,
        label=label,
        capacity=0,
        margin=0.0,
        partition="",
        status=IncidentForecastStatus.CREATED,
    )


class IncidentForecastRule(Protocol):
    """A rule a incident forecast must pass. Check returns its problems, or none."""

    def check(self, item: IncidentForecast) -> list[str]: ...


@dataclass
class IncidentForecastAllowedLabelRule:
    allowed: list[str]

    def check(self, item: IncidentForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class IncidentForecastRequiredCodeRule:
    message: str

    def check(self, item: IncidentForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentForecastCodePrefixRule:
    prefix: str

    def check(self, item: IncidentForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentForecastPartitionLengthRule:
    max_length: int

    def check(self, item: IncidentForecast) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentForecastValidator:
    """Runs every rule of a incident forecast."""

    rules: list[IncidentForecastRule]

    def validate(self, item: IncidentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_forecast_validator() -> IncidentForecastValidator:
    return IncidentForecastValidator(
        rules=[IncidentForecastAllowedLabelRule(allowed=["seasonal", "primary"]), IncidentForecastRequiredCodeRule(message="incident forecast needs an entry"), IncidentForecastCodePrefixRule(prefix="X"), IncidentForecastPartitionLengthRule(max_length=16)],
    )


class IncidentForecastStore(Protocol):
    """Keeps incident forecasts by code."""

    def find(self, code: str) -> IncidentForecast | None: ...

    def save(self, item: IncidentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentForecast]: ...


@dataclass
class MemoryIncidentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentForecast]
    order: list[str]

    def find(self, code: str) -> IncidentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentForecast) -> None:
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

    def list(self) -> list[IncidentForecast]:
        out: list[IncidentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_forecast_store() -> IncidentForecastStore:
    return MemoryIncidentForecastStore(items={}, order=[])


@dataclass
class CachedIncidentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentForecastStore
    entries: dict[str, IncidentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentForecast]:
        return self.inner.list()


def new_cached_incident_forecast_store(
    inner: MemoryIncidentForecastStore,
    ttl: int,
    clock: Clock,
) -> IncidentForecastStore:
    return CachedIncidentForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentForecastQuery:
    """Selects incident forecasts. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentForecast]) -> list[IncidentForecast]:
        matched: list[IncidentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_forecasts(store: IncidentForecastStore, query: IncidentForecastQuery) -> list[IncidentForecast]:
    return query.apply(store.list())


class IncidentForecastStep(Protocol):
    """One step of the incident forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentForecast, value: float) -> float: ...


@dataclass
class IncidentForecastCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: IncidentForecast, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RoundingIncidentForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelIncidentForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: IncidentForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedIncidentForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIncidentForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentIncidentForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentForecastEngine:
    """Runs the incident forecast steps in order and keeps a trace of each."""

    steps: list[IncidentForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentForecast) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[IncidentForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_forecast_engine(flags: Registry) -> IncidentForecastEngine:
    return IncidentForecastEngine(
        steps=[IncidentForecastCapacityOffsetAdjuster(weight=1.32), RoundingIncidentForecastAdjuster(step=0.25), LabelIncidentForecastAdjuster(factors={"east": 1.37, "retail": 1.03, "west": 0.98}), FlaggedIncidentForecastAdjuster(flags=flags, flag="incident-forecast-weighted", percent=5.1), CapIncidentForecastAdjuster(cap=5663.0), PercentIncidentForecastAdjuster(percent=-16.0)],
        trace=[],
        floor=3.6,
        ceiling=46543.6,
    )


@dataclass
class IncidentForecastReport:
    """Totals of incident forecasts by label."""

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


def build_incident_forecast_report(
    title: str,
    items: list[IncidentForecast],
    clock: Clock,
) -> IncidentForecastReport:
    groups: dict[str, list[IncidentForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return IncidentForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_incident_forecast_code(code: str) -> str:
    """Puts a incident forecast code in its canonical IF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IF-"):
        return clean
    return f"IF-{clean.replace(' ', '-')}"
