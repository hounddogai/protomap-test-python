"""Rolling certification forecasts: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.threshold.steward_threshold import StewardThreshold
from acme_data.domains.catalogops.steward.threshold.tiered_steward_milestone import (
    classify_tiered_steward_milestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingCertificationForecastStatus(StrEnum):
    """Where a rolling certification forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingCertificationForecast:
    """A rolling certification forecast. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    maximum: float
    timezone: str
    attempts: int
    drift: float
    unit: str
    amount: float
    status: RollingCertificationForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCertificationForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingCertificationForecastStatus) -> bool:
        match self.status:
            case RollingCertificationForecastStatus.REQUESTED:
                return next_ == RollingCertificationForecastStatus.REVOKED or next_ == RollingCertificationForecastStatus.EXPIRED
            case RollingCertificationForecastStatus.GRANTED:
                match next_:
                    case RollingCertificationForecastStatus.EXPIRED:
                        return True
                return False
            case RollingCertificationForecastStatus.REVOKED:
                return next_ == RollingCertificationForecastStatus.EXPIRED
        return False

    def move_to(self, next_: RollingCertificationForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling certification forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.attempts) * self.drift, 2)

    def copy(self) -> RollingCertificationForecast:
        return RollingCertificationForecast(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            maximum=self.maximum,
            timezone=self.timezone,
            attempts=self.attempts,
            drift=self.drift,
            unit=self.unit,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_certification_forecast(code: str, name: str) -> RollingCertificationForecast:
    """Starts a rolling certification forecast in status requested."""
    return RollingCertificationForecast(
        code=code,
        name=name,
        grace_days=0,
        maximum=0.0,
        timezone="",
        attempts=0,
        drift=0.0,
        unit="",
        amount=0.0,
        status=RollingCertificationForecastStatus.REQUESTED,
    )


class RollingCertificationForecastRule(Protocol):
    """A rule a rolling certification forecast must pass. Check returns its problems, or none."""

    def check(self, item: RollingCertificationForecast) -> list[str]: ...


@dataclass
class RollingCertificationForecastRequiredCodeRule:
    message: str

    def check(self, item: RollingCertificationForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCertificationForecastCodePrefixRule:
    prefix: str

    def check(self, item: RollingCertificationForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingCertificationForecastCodeLengthRule:
    max_length: int

    def check(self, item: RollingCertificationForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCertificationForecastValidator:
    """Runs every rule of a rolling certification forecast."""

    rules: list[RollingCertificationForecastRule]

    def validate(self, item: RollingCertificationForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingCertificationForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCertificationForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_certification_forecast_validator() -> RollingCertificationForecastValidator:
    return RollingCertificationForecastValidator(
        rules=[RollingCertificationForecastRequiredCodeRule(message="rolling certification forecast needs a value"), RollingCertificationForecastCodePrefixRule(prefix="X"), RollingCertificationForecastCodeLengthRule(max_length=16)],
    )


class RollingCertificationForecastStore(Protocol):
    """Keeps rolling certification forecasts by code."""

    def find(self, code: str) -> RollingCertificationForecast | None: ...

    def save(self, item: RollingCertificationForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCertificationForecast]: ...


@dataclass
class MemoryRollingCertificationForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCertificationForecast]
    order: list[str]

    def find(self, code: str) -> RollingCertificationForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCertificationForecast) -> None:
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

    def list(self) -> list[RollingCertificationForecast]:
        out: list[RollingCertificationForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_certification_forecast_store() -> RollingCertificationForecastStore:
    return MemoryRollingCertificationForecastStore(items={}, order=[])


@dataclass
class CachedRollingCertificationForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCertificationForecastStore
    entries: dict[str, RollingCertificationForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCertificationForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCertificationForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCertificationForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCertificationForecast]:
        return self.inner.list()


def new_cached_rolling_certification_forecast_store(
    inner: MemoryRollingCertificationForecastStore,
    ttl: int,
    clock: Clock,
) -> RollingCertificationForecastStore:
    return CachedRollingCertificationForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCertificationForecastQuery:
    """Selects rolling certification forecasts. Empty fields match all."""

    unit: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCertificationForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCertificationForecast]) -> list[RollingCertificationForecast]:
        matched: list[RollingCertificationForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_certification_forecasts(
    store: RollingCertificationForecastStore,
    query: RollingCertificationForecastQuery,
) -> list[RollingCertificationForecast]:
    return query.apply(store.list())


class RollingCertificationForecastStep(Protocol):
    """One step of the rolling certification forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCertificationForecast, value: float) -> float: ...


@dataclass
class RoundingRollingCertificationForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCertificationForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingCertificationForecastDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: RollingCertificationForecast, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedRollingCertificationForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCertificationForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingCertificationForecastEngine:
    """Runs the rolling certification forecast steps in order and keeps a trace of each."""

    steps: list[RollingCertificationForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingCertificationForecast) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCertificationForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_certification_forecast_engine(flags: Registry) -> RollingCertificationForecastEngine:
    return RollingCertificationForecastEngine(
        steps=[RoundingRollingCertificationForecastAdjuster(step=0.25), RollingCertificationForecastDriftOffsetAdjuster(weight=1.86), FlaggedRollingCertificationForecastAdjuster(flags=flags, flag="rolling-certification-forecast-legacy", percent=-9.9)],
        trace=[],
        floor=3.2,
        ceiling=61233.2,
    )


@dataclass
class RollingCertificationForecastView:
    """How screens and exports show a rolling certification forecast."""

    code_text: str
    name: str
    grace_days_text: str
    maximum_text: str
    timezone: str
    attempts: str
    drift: str
    unit_text: str
    amount: str
    status_label: str


def to_rolling_certification_forecast_view(item: RollingCertificationForecast) -> RollingCertificationForecastView:
    return RollingCertificationForecastView(
        code_text=truncate(item.code, 120),
        name=item.name,
        grace_days_text=str(item.grace_days),
        maximum_text=format(item.maximum, ".2f"),
        timezone=item.timezone,
        attempts=str(item.attempts),
        drift=format(item.drift, ".2f"),
        unit_text=truncate(item.unit, 120),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_certification_forecast_views(
    items: list[RollingCertificationForecast],
) -> list[RollingCertificationForecastView]:
    views: list[RollingCertificationForecastView] = []
    for item in items:
        views.append(to_rolling_certification_forecast_view(item))
    return views


def sum_rolling_certification_forecast_view(view: RollingCertificationForecastView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_maximum = float(view.maximum_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_grace_days) + parsed_maximum + float(parsed_attempts)


@dataclass
class RollingCertificationForecastReport:
    """Totals of rolling certification forecasts by unit."""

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


def build_rolling_certification_forecast_report(
    title: str,
    items: list[RollingCertificationForecast],
    clock: Clock,
) -> RollingCertificationForecastReport:
    groups: dict[str, list[RollingCertificationForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingCertificationForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return RollingCertificationForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingCertificationForecastService:
    """Moves rolling certification forecasts through their life cycle and keeps a journal of what it did."""

    store: RollingCertificationForecastStore
    validator: RollingCertificationForecastValidator
    clock: Clock
    journal: list[str]
    engine: RollingCertificationForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingCertificationForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingCertificationForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling certification forecast {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_rolling_certification_forecast_service(
    store: RollingCertificationForecastStore,
    clock: Clock,
    flags: Registry,
) -> RollingCertificationForecastService:
    return RollingCertificationForecastService(
        store=store,
        validator=default_rolling_certification_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_certification_forecast_engine(flags),
    )


def merge_rolling_certification_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_certification_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_steward_thresholds_for_forecast(items: list[StewardThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_rolling_certification_forecasts_from_threshold(
    items: list[StewardThreshold],
) -> list[RollingCertificationForecast]:
    out: list[RollingCertificationForecast] = []
    for item in items:
        derived = new_rolling_certification_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_rolling_certification_forecast(item: RollingCertificationForecast) -> str:
    return classify_tiered_steward_milestone(item.weighted_total())
