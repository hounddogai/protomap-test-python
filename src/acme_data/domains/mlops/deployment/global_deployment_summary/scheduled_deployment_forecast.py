"""Scheduled deployment forecasts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledDeploymentForecastStatus(StrEnum):
    """Where a scheduled deployment forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledDeploymentForecast:
    """One scheduled deployment forecast, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    duration_minutes: int
    margin: float
    partition: str
    row_count: int
    job_id: str
    status: ScheduledDeploymentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeploymentForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeploymentForecastStatus) -> bool:
        match self.status:
            case ScheduledDeploymentForecastStatus.REQUESTED:
                match next_:
                    case ScheduledDeploymentForecastStatus.REVOKED | ScheduledDeploymentForecastStatus.EXPIRED:
                        return True
                return False
            case ScheduledDeploymentForecastStatus.GRANTED:
                match next_:
                    case ScheduledDeploymentForecastStatus.EXPIRED:
                        return True
                return False
            case ScheduledDeploymentForecastStatus.REVOKED:
                match next_:
                    case ScheduledDeploymentForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDeploymentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled deployment forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled deployment forecast'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.margin - float(self.duration_minutes), 2)

    def copy(self) -> ScheduledDeploymentForecast:
        return ScheduledDeploymentForecast(
            code=self.code,
            name=self.name,
            segment=self.segment,
            duration_minutes=self.duration_minutes,
            margin=self.margin,
            partition=self.partition,
            row_count=self.row_count,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_deployment_forecast(code: str, name: str) -> ScheduledDeploymentForecast:
    """Starts a scheduled deployment forecast in status requested."""
    return ScheduledDeploymentForecast(
        code=code,
        name=name,
        segment="",
        duration_minutes=0,
        margin=0.0,
        partition="",
        row_count=0,
        job_id="",
        status=ScheduledDeploymentForecastStatus.REQUESTED,
    )


class ScheduledDeploymentForecastRule(Protocol):
    """A rule a scheduled deployment forecast must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDeploymentForecast) -> list[str]: ...


@dataclass
class ScheduledDeploymentForecastRequiredPartitionRule:
    message: str

    def check(self, item: ScheduledDeploymentForecast) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeploymentForecastRequiredNameRule:
    message: str

    def check(self, item: ScheduledDeploymentForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeploymentForecastRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledDeploymentForecast) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeploymentForecastNameLengthRule:
    max_length: int

    def check(self, item: ScheduledDeploymentForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDeploymentForecastValidator:
    """Runs every rule of a scheduled deployment forecast."""

    rules: list[ScheduledDeploymentForecastRule]

    def validate(self, item: ScheduledDeploymentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDeploymentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDeploymentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_deployment_forecast_validator() -> ScheduledDeploymentForecastValidator:
    return ScheduledDeploymentForecastValidator(
        rules=[ScheduledDeploymentForecastRequiredPartitionRule(message="scheduled deployment forecast needs this field"), ScheduledDeploymentForecastRequiredNameRule(message="scheduled deployment forecast needs this field"), ScheduledDeploymentForecastRequiredSegmentRule(message="scheduled deployment forecast needs a value"), ScheduledDeploymentForecastNameLengthRule(max_length=32)],
    )


class ScheduledDeploymentForecastStore(Protocol):
    """Keeps scheduled deployment forecasts by code."""

    def find(self, code: str) -> ScheduledDeploymentForecast | None: ...

    def save(self, item: ScheduledDeploymentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDeploymentForecast]: ...


@dataclass
class MemoryScheduledDeploymentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDeploymentForecast]
    order: list[str]

    def find(self, code: str) -> ScheduledDeploymentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDeploymentForecast) -> None:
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

    def list(self) -> list[ScheduledDeploymentForecast]:
        out: list[ScheduledDeploymentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_deployment_forecast_store() -> ScheduledDeploymentForecastStore:
    return MemoryScheduledDeploymentForecastStore(items={}, order=[])


@dataclass
class CachedScheduledDeploymentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDeploymentForecastStore
    entries: dict[str, ScheduledDeploymentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDeploymentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDeploymentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDeploymentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDeploymentForecast]:
        return self.inner.list()


def new_cached_scheduled_deployment_forecast_store(
    inner: MemoryScheduledDeploymentForecastStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDeploymentForecastStore:
    return CachedScheduledDeploymentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDeploymentForecastQuery:
    """Selects scheduled deployment forecasts. Empty fields match all."""

    segment: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDeploymentForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDeploymentForecast]) -> list[ScheduledDeploymentForecast]:
        matched: list[ScheduledDeploymentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_deployment_forecasts(
    store: ScheduledDeploymentForecastStore,
    query: ScheduledDeploymentForecastQuery,
) -> list[ScheduledDeploymentForecast]:
    return query.apply(store.list())


class ScheduledDeploymentForecastModifier(Protocol):
    """One step of the scheduled deployment forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeploymentForecast, value: float) -> float: ...


@dataclass
class PercentScheduledDeploymentForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledDeploymentForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledDeploymentForecastMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ScheduledDeploymentForecast, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapScheduledDeploymentForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDeploymentForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentScheduledDeploymentForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduledDeploymentForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduledDeploymentForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDeploymentForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledDeploymentForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledDeploymentForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledDeploymentForecastEngine:
    """Runs the scheduled deployment forecast steps in order and keeps a trace of each."""

    steps: list[ScheduledDeploymentForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledDeploymentForecast) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ScheduledDeploymentForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_deployment_forecast_engine(flags: Registry) -> ScheduledDeploymentForecastEngine:
    return ScheduledDeploymentForecastEngine(
        steps=[PercentScheduledDeploymentForecastAdjuster(percent=-11.2), ScheduledDeploymentForecastMarginOffsetAdjuster(weight=1.21), CapScheduledDeploymentForecastAdjuster(cap=4633.0), SegmentScheduledDeploymentForecastAdjuster(factors={"north": 1.28, "south": 1.26, "west": 0.98}), FlaggedScheduledDeploymentForecastAdjuster(flags=flags, flag="scheduled-deployment-forecast-strict", percent=2.4), TieredScheduledDeploymentForecastAdjuster(bounds=[2690.0, 3879.0, 4892.0], rates=[1.19, 1.18, 0.94])],
        trace=[],
        floor=3.9,
        ceiling=2622.4,
    )


@dataclass
class ScheduledDeploymentForecastView:
    """How screens and exports show a scheduled deployment forecast."""

    code_text: str
    name_text: str
    segment_text: str
    duration_minutes: str
    margin_text: str
    partition: str
    row_count_text: str
    job_id: str
    status_label: str


def to_scheduled_deployment_forecast_view(item: ScheduledDeploymentForecast) -> ScheduledDeploymentForecastView:
    return ScheduledDeploymentForecastView(
        code_text=item.code,
        name_text=item.name,
        segment_text=truncate(item.segment, 80),
        duration_minutes=str(item.duration_minutes),
        margin_text=format(item.margin, ".2f"),
        partition=item.partition,
        row_count_text=str(item.row_count),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_deployment_forecast_views(
    items: list[ScheduledDeploymentForecast],
) -> list[ScheduledDeploymentForecastView]:
    views: list[ScheduledDeploymentForecastView] = []
    for item in items:
        views.append(to_scheduled_deployment_forecast_view(item))
    return views


def sum_scheduled_deployment_forecast_view(view: ScheduledDeploymentForecastView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_margin = float(view.margin_text)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_duration_minutes) + parsed_margin + float(parsed_row_count)


@dataclass
class ScheduledDeploymentForecastReport:
    """Totals of scheduled deployment forecasts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_scheduled_deployment_forecast_report(
    title: str,
    items: list[ScheduledDeploymentForecast],
    clock: Clock,
) -> ScheduledDeploymentForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledDeploymentForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledDeploymentForecastDesk:
    """Moves scheduled deployment forecasts through their life cycle and keeps a journal of what it did."""

    store: ScheduledDeploymentForecastStore
    validator: ScheduledDeploymentForecastValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledDeploymentForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled deployment forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledDeploymentForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled deployment forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledDeploymentForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled deployment forecast {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_scheduled_deployment_forecast_desk(
    store: ScheduledDeploymentForecastStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledDeploymentForecastDesk:
    return ScheduledDeploymentForecastDesk(
        store=store,
        validator=default_scheduled_deployment_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_deployment_forecast_engine(flags),
    )


def scheduled_deployment_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_scheduled_deployment_forecast_code(code: str) -> str:
    """Puts a scheduled deployment forecast code in its canonical SDF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDF-"):
        return clean
    return f"SDF-{clean.replace(' ', '-')}"


def probe_scheduled_deployment_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-deployment-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
