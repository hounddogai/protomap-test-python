"""Rolling schedule forecasts: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.checkpoint.capped_cell_run_override import (
    CappedCellRunOverride,
    capped_cell_run_override_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollingScheduleForecastStatus(StrEnum):
    """Where a rolling schedule forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingScheduleForecast:
    """The record of a rolling schedule forecast and its current status."""

    code: str
    title: str
    starts_at: int
    job_id: str
    model_id: str
    score: float
    rate: float
    channel: str
    category: str
    version: int
    status: RollingScheduleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingScheduleForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingScheduleForecastStatus) -> bool:
        match self.status:
            case RollingScheduleForecastStatus.PROPOSED:
                match next_:
                    case RollingScheduleForecastStatus.APPROVED:
                        return True
                return False
            case RollingScheduleForecastStatus.APPROVED:
                return next_ == RollingScheduleForecastStatus.REJECTED or next_ == RollingScheduleForecastStatus.WITHDRAWN
            case RollingScheduleForecastStatus.REJECTED:
                match next_:
                    case RollingScheduleForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingScheduleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling schedule forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(float(self.version) - self.score, 2)

    def copy(self) -> RollingScheduleForecast:
        return RollingScheduleForecast(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            job_id=self.job_id,
            model_id=self.model_id,
            score=self.score,
            rate=self.rate,
            channel=self.channel,
            category=self.category,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_schedule_forecast(code: str, title: str) -> RollingScheduleForecast:
    """Starts a rolling schedule forecast in status proposed."""
    return RollingScheduleForecast(
        code=code,
        title=title,
        starts_at=0,
        job_id="",
        model_id="",
        score=0.0,
        rate=0.0,
        channel="",
        category="",
        version=0,
        status=RollingScheduleForecastStatus.PROPOSED,
    )


class RollingScheduleForecastRule(Protocol):
    """A rule a rolling schedule forecast must pass. Check returns its problems, or none."""

    def check(self, item: RollingScheduleForecast) -> list[str]: ...


@dataclass
class RollingScheduleForecastModelIdLengthRule:
    max_length: int

    def check(self, item: RollingScheduleForecast) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingScheduleForecastRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingScheduleForecast) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RollingScheduleForecastRequiredTitleRule:
    message: str

    def check(self, item: RollingScheduleForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingScheduleForecastRequiredModelIdRule:
    message: str

    def check(self, item: RollingScheduleForecast) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingScheduleForecastCodePrefixRule:
    prefix: str

    def check(self, item: RollingScheduleForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingScheduleForecastValidator:
    """Runs every rule of a rolling schedule forecast."""

    rules: list[RollingScheduleForecastRule]

    def validate(self, item: RollingScheduleForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingScheduleForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingScheduleForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_schedule_forecast_validator() -> RollingScheduleForecastValidator:
    return RollingScheduleForecastValidator(
        rules=[RollingScheduleForecastModelIdLengthRule(max_length=120), RollingScheduleForecastRateRangeRule(min=9.6, max=366.6), RollingScheduleForecastRequiredTitleRule(message="rolling schedule forecast needs a value"), RollingScheduleForecastRequiredModelIdRule(message="rolling schedule forecast needs an entry"), RollingScheduleForecastCodePrefixRule(prefix="ACM")],
    )


class RollingScheduleForecastStore(Protocol):
    """Keeps rolling schedule forecasts by code."""

    def find(self, code: str) -> RollingScheduleForecast | None: ...

    def save(self, item: RollingScheduleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingScheduleForecast]: ...


@dataclass
class MemoryRollingScheduleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingScheduleForecast]
    order: list[str]

    def find(self, code: str) -> RollingScheduleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingScheduleForecast) -> None:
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

    def list(self) -> list[RollingScheduleForecast]:
        out: list[RollingScheduleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_schedule_forecast_store() -> RollingScheduleForecastStore:
    return MemoryRollingScheduleForecastStore(items={}, order=[])


@dataclass
class CachedRollingScheduleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingScheduleForecastStore
    entries: dict[str, RollingScheduleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingScheduleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingScheduleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingScheduleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingScheduleForecast]:
        return self.inner.list()


def new_cached_rolling_schedule_forecast_store(
    inner: MemoryRollingScheduleForecastStore,
    ttl: int,
    clock: Clock,
) -> RollingScheduleForecastStore:
    return CachedRollingScheduleForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingScheduleForecastQuery:
    """Selects rolling schedule forecasts. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingScheduleForecast) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingScheduleForecast]) -> list[RollingScheduleForecast]:
        matched: list[RollingScheduleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_schedule_forecasts(
    store: RollingScheduleForecastStore,
    query: RollingScheduleForecastQuery,
) -> list[RollingScheduleForecast]:
    return query.apply(store.list())


class RollingScheduleForecastStep(Protocol):
    """One step of the rolling schedule forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingScheduleForecast, value: float) -> float: ...


@dataclass
class TieredRollingScheduleForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingScheduleForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingScheduleForecastStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: RollingScheduleForecast, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapRollingScheduleForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingScheduleForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRollingScheduleForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingScheduleForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelRollingScheduleForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RollingScheduleForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingScheduleForecastEngine:
    """Runs the rolling schedule forecast steps in order and keeps a trace of each."""

    steps: list[RollingScheduleForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingScheduleForecast) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[RollingScheduleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_schedule_forecast_engine() -> RollingScheduleForecastEngine:
    return RollingScheduleForecastEngine(
        steps=[TieredRollingScheduleForecastAdjuster(bounds=[4521.0, 7076.0], rates=[0.88, 1.01]), RollingScheduleForecastStartsAtOffsetAdjuster(weight=0.66), CapRollingScheduleForecastAdjuster(cap=18766.0), PercentRollingScheduleForecastAdjuster(percent=-6.2), ChannelRollingScheduleForecastAdjuster(factors={"north": 0.97, "south": 1.17, "retail": 1.23})],
        trace=[],
        floor=2.8,
        ceiling=77435.6,
    )


@dataclass
class RollingScheduleForecastView:
    """How screens and exports show a rolling schedule forecast."""

    code: str
    title_text: str
    starts_at: str
    job_id: str
    model_id: str
    score_text: str
    rate: str
    channel: str
    category_text: str
    version: str
    status_label: str


def to_rolling_schedule_forecast_view(item: RollingScheduleForecast) -> RollingScheduleForecastView:
    return RollingScheduleForecastView(
        code=item.code,
        title_text=item.title,
        starts_at=str(item.starts_at),
        job_id=truncate(item.job_id, 120),
        model_id=truncate(item.model_id, 120),
        score_text=format(item.score, ".2f"),
        rate=format(item.rate, ".2f"),
        channel=truncate(item.channel, 64),
        category_text=truncate(item.category, 40),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_schedule_forecast_views(items: list[RollingScheduleForecast]) -> list[RollingScheduleForecastView]:
    views: list[RollingScheduleForecastView] = []
    for item in items:
        views.append(to_rolling_schedule_forecast_view(item))
    return views


def sum_rolling_schedule_forecast_view(view: RollingScheduleForecastView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_score = float(view.score_text)
    parsed_rate = float(view.rate)
    return float(parsed_starts_at) + parsed_score + parsed_rate


@dataclass
class RollingScheduleForecastCoordinator:
    """Moves rolling schedule forecasts through their life cycle and keeps a journal of what it did."""

    store: RollingScheduleForecastStore
    validator: RollingScheduleForecastValidator
    clock: Clock
    journal: list[str]
    engine: RollingScheduleForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling schedule forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingScheduleForecastStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling schedule forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingScheduleForecastStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling schedule forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_schedule_forecast_coordinator(
    store: RollingScheduleForecastStore,
    clock: Clock,
) -> RollingScheduleForecastCoordinator:
    return RollingScheduleForecastCoordinator(
        store=store,
        validator=default_rolling_schedule_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_schedule_forecast_engine(),
    )


def normalize_rolling_schedule_forecast_code(code: str) -> str:
    """Puts a rolling schedule forecast code in its canonical RSF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSF-"):
        return clean
    return f"RSF-{clean.replace(' ', '-')}"


def rolling_schedule_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def rolling_schedule_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_capped_cell_run_overrides_for_forecast(items: list[CappedCellRunOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_rolling_schedule_forecasts_from_override(
    items: list[CappedCellRunOverride],
) -> list[RollingScheduleForecast]:
    out: list[RollingScheduleForecast] = []
    for item in items:
        derived = new_rolling_schedule_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_rolling_schedule_forecast(item: RollingScheduleForecast) -> str:
    return capped_cell_run_override_bucket(item.projected_value())
