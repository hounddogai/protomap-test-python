"""Scheduled chargeback forecasts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledChargebackForecastStatus(StrEnum):
    """Where a scheduled chargeback forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledChargebackForecast:
    """A scheduled chargeback forecast as the chargeback team keeps it."""

    code: str
    name: str
    visible: bool
    rate: float
    pinned: bool
    currency: str
    retries: int
    status: ScheduledChargebackForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledChargebackForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledChargebackForecastStatus) -> bool:
        match self.status:
            case ScheduledChargebackForecastStatus.IDLE:
                match next_:
                    case ScheduledChargebackForecastStatus.WARMING:
                        return True
                return False
            case ScheduledChargebackForecastStatus.WARMING:
                match next_:
                    case ScheduledChargebackForecastStatus.READY | ScheduledChargebackForecastStatus.STOPPED:
                        return True
                return False
            case ScheduledChargebackForecastStatus.READY:
                return next_ == ScheduledChargebackForecastStatus.DRAINING
            case ScheduledChargebackForecastStatus.DRAINING:
                match next_:
                    case ScheduledChargebackForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledChargebackForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled chargeback forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(self.rate - float(self.retries), 2)

    def copy(self) -> ScheduledChargebackForecast:
        return ScheduledChargebackForecast(
            code=self.code,
            name=self.name,
            visible=self.visible,
            rate=self.rate,
            pinned=self.pinned,
            currency=self.currency,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_chargeback_forecast(code: str, name: str) -> ScheduledChargebackForecast:
    """Starts a scheduled chargeback forecast in status idle."""
    return ScheduledChargebackForecast(
        code=code,
        name=name,
        visible=False,
        rate=0.0,
        pinned=False,
        currency="",
        retries=0,
        status=ScheduledChargebackForecastStatus.IDLE,
    )


class ScheduledChargebackForecastRule(Protocol):
    """A rule a scheduled chargeback forecast must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledChargebackForecast) -> list[str]: ...


@dataclass
class ScheduledChargebackForecastCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledChargebackForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledChargebackForecastRequiredCodeRule:
    message: str

    def check(self, item: ScheduledChargebackForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackForecastAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledChargebackForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class ScheduledChargebackForecastRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledChargebackForecast) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledChargebackForecastRequiredNameRule:
    message: str

    def check(self, item: ScheduledChargebackForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackForecastValidator:
    """Runs every rule of a scheduled chargeback forecast."""

    rules: list[ScheduledChargebackForecastRule]

    def validate(self, item: ScheduledChargebackForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledChargebackForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledChargebackForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_chargeback_forecast_validator() -> ScheduledChargebackForecastValidator:
    return ScheduledChargebackForecastValidator(
        rules=[ScheduledChargebackForecastCodeLengthRule(max_length=32), ScheduledChargebackForecastRequiredCodeRule(message="scheduled chargeback forecast needs an entry"), ScheduledChargebackForecastAllowedNameRule(allowed=["rolling", "capped", "primary"]), ScheduledChargebackForecastRetriesRangeRule(min=32, max=32), ScheduledChargebackForecastRequiredNameRule(message="scheduled chargeback forecast needs a value")],
    )


class ScheduledChargebackForecastStore(Protocol):
    """Keeps scheduled chargeback forecasts by code."""

    def find(self, code: str) -> ScheduledChargebackForecast | None: ...

    def save(self, item: ScheduledChargebackForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledChargebackForecast]: ...


@dataclass
class MemoryScheduledChargebackForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledChargebackForecast]
    order: list[str]

    def find(self, code: str) -> ScheduledChargebackForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledChargebackForecast) -> None:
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

    def list(self) -> list[ScheduledChargebackForecast]:
        out: list[ScheduledChargebackForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_chargeback_forecast_store() -> ScheduledChargebackForecastStore:
    return MemoryScheduledChargebackForecastStore(items={}, order=[])


@dataclass
class CachedScheduledChargebackForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledChargebackForecastStore
    entries: dict[str, ScheduledChargebackForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledChargebackForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledChargebackForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledChargebackForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledChargebackForecast]:
        return self.inner.list()


def new_cached_scheduled_chargeback_forecast_store(
    inner: MemoryScheduledChargebackForecastStore,
    ttl: int,
    clock: Clock,
) -> ScheduledChargebackForecastStore:
    return CachedScheduledChargebackForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledChargebackForecastQuery:
    """Selects scheduled chargeback forecasts. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledChargebackForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledChargebackForecast]) -> list[ScheduledChargebackForecast]:
        matched: list[ScheduledChargebackForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_chargeback_forecasts(
    store: ScheduledChargebackForecastStore,
    query: ScheduledChargebackForecastQuery,
) -> list[ScheduledChargebackForecast]:
    return query.apply(store.list())


class ScheduledChargebackForecastAdjuster(Protocol):
    """One step of the scheduled chargeback forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledChargebackForecast, value: float) -> float: ...


@dataclass
class NameScheduledChargebackForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledChargebackForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledChargebackForecastRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ScheduledChargebackForecast, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredScheduledChargebackForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledChargebackForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledChargebackForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledChargebackForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledChargebackForecastEngine:
    """Runs the scheduled chargeback forecast steps in order and keeps a trace of each."""

    steps: list[ScheduledChargebackForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledChargebackForecast) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ScheduledChargebackForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_chargeback_forecast_engine() -> ScheduledChargebackForecastEngine:
    return ScheduledChargebackForecastEngine(
        steps=[NameScheduledChargebackForecastAdjuster(factors={"central": 1.01, "retail": 1.15, "south": 1.4}), ScheduledChargebackForecastRetriesOffsetAdjuster(weight=1.05), TieredScheduledChargebackForecastAdjuster(bounds=[934.0, 7189.0], rates=[1.17, 1.02]), PercentScheduledChargebackForecastAdjuster(percent=-10.8)],
        trace=[],
        floor=0.0,
        ceiling=6700.4,
    )


@dataclass
class ScheduledChargebackForecastView:
    """How screens and exports show a scheduled chargeback forecast."""

    code: str
    name_text: str
    visible: str
    rate_text: str
    pinned: str
    currency: str
    retries: str
    status_label: str


def to_scheduled_chargeback_forecast_view(item: ScheduledChargebackForecast) -> ScheduledChargebackForecastView:
    return ScheduledChargebackForecastView(
        code=item.code,
        name_text=truncate(item.name, 64),
        visible=f"{item.visible}",
        rate_text=format(item.rate, ".2f"),
        pinned=f"{item.pinned}",
        currency=item.currency,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_chargeback_forecast_views(
    items: list[ScheduledChargebackForecast],
) -> list[ScheduledChargebackForecastView]:
    views: list[ScheduledChargebackForecastView] = []
    for item in items:
        views.append(to_scheduled_chargeback_forecast_view(item))
    return views


def sum_scheduled_chargeback_forecast_view(view: ScheduledChargebackForecastView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_retries = int(view.retries)
    return parsed_rate + float(parsed_retries)


def normalize_scheduled_chargeback_forecast_code(code: str) -> str:
    """Puts a scheduled chargeback forecast code in its canonical SCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCF-"):
        return clean
    return f"SCF-{clean.replace(' ', '-')}"


def scheduled_chargeback_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_scheduled_chargeback_forecast(score: float) -> str:
    """Names the band a scheduled chargeback forecast score falls in."""
    if score < 19.6:
        return "low"
    if score < 21.8:
        return "ok"
    if score < 29.4:
        return "critical"
    if score < 57.7:
        return "minimal"
    return "watch"


def scheduled_chargeback_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
