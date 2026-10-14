"""Default chargeback forecasts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultChargebackForecastStatus(StrEnum):
    """Where a default chargeback forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultChargebackForecast:
    """The record of a default chargeback forecast and its current status."""

    code: str
    name: str
    description: str
    contact_email: str
    column: str
    notes: str
    floor_value: float
    retries: int
    job_id: str
    unit: str
    priority: int
    status: DefaultChargebackForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultChargebackForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultChargebackForecastStatus) -> bool:
        match self.status:
            case DefaultChargebackForecastStatus.IDLE:
                return next_ == DefaultChargebackForecastStatus.WARMING or next_ == DefaultChargebackForecastStatus.READY
            case DefaultChargebackForecastStatus.WARMING:
                match next_:
                    case DefaultChargebackForecastStatus.READY | DefaultChargebackForecastStatus.STOPPED:
                        return True
                return False
            case DefaultChargebackForecastStatus.READY:
                return next_ == DefaultChargebackForecastStatus.DRAINING or next_ == DefaultChargebackForecastStatus.STOPPED
            case DefaultChargebackForecastStatus.DRAINING:
                return next_ == DefaultChargebackForecastStatus.STOPPED
        return False

    def move_to(self, next_: DefaultChargebackForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default chargeback forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default chargeback forecast'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.priority) + float(self.retries), 2)

    def copy(self) -> DefaultChargebackForecast:
        return DefaultChargebackForecast(
            code=self.code,
            name=self.name,
            description=self.description,
            contact_email=self.contact_email,
            column=self.column,
            notes=self.notes,
            floor_value=self.floor_value,
            retries=self.retries,
            job_id=self.job_id,
            unit=self.unit,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_chargeback_forecast(code: str, name: str) -> DefaultChargebackForecast:
    """Starts a default chargeback forecast in status idle."""
    return DefaultChargebackForecast(
        code=code,
        name=name,
        description="",
        contact_email="",
        column="",
        notes="",
        floor_value=0.0,
        retries=0,
        job_id="",
        unit="",
        priority=0,
        status=DefaultChargebackForecastStatus.IDLE,
    )


class DefaultChargebackForecastRule(Protocol):
    """A rule a default chargeback forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultChargebackForecast) -> list[str]: ...


@dataclass
class DefaultChargebackForecastAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultChargebackForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class DefaultChargebackForecastRequiredNameRule:
    message: str

    def check(self, item: DefaultChargebackForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultChargebackForecastDescriptionLengthRule:
    max_length: int

    def check(self, item: DefaultChargebackForecast) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultChargebackForecastRequiredContactEmailRule:
    message: str

    def check(self, item: DefaultChargebackForecast) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultChargebackForecastValidator:
    """Runs every rule of a default chargeback forecast."""

    rules: list[DefaultChargebackForecastRule]

    def validate(self, item: DefaultChargebackForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultChargebackForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultChargebackForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_chargeback_forecast_validator() -> DefaultChargebackForecastValidator:
    return DefaultChargebackForecastValidator(
        rules=[DefaultChargebackForecastAllowedCodeRule(allowed=["fallback", "weighted", "regional"]), DefaultChargebackForecastRequiredNameRule(message="default chargeback forecast needs a value"), DefaultChargebackForecastDescriptionLengthRule(max_length=80), DefaultChargebackForecastRequiredContactEmailRule(message="default chargeback forecast needs a value")],
    )


class DefaultChargebackForecastStore(Protocol):
    """Keeps default chargeback forecasts by code."""

    def find(self, code: str) -> DefaultChargebackForecast | None: ...

    def save(self, item: DefaultChargebackForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultChargebackForecast]: ...


@dataclass
class MemoryDefaultChargebackForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultChargebackForecast]
    order: list[str]

    def find(self, code: str) -> DefaultChargebackForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultChargebackForecast) -> None:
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

    def list(self) -> list[DefaultChargebackForecast]:
        out: list[DefaultChargebackForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_chargeback_forecast_store() -> DefaultChargebackForecastStore:
    return MemoryDefaultChargebackForecastStore(items={}, order=[])


@dataclass
class CachedDefaultChargebackForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultChargebackForecastStore
    entries: dict[str, DefaultChargebackForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultChargebackForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultChargebackForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultChargebackForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultChargebackForecast]:
        return self.inner.list()


def new_cached_default_chargeback_forecast_store(
    inner: MemoryDefaultChargebackForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultChargebackForecastStore:
    return CachedDefaultChargebackForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultChargebackForecastQuery:
    """Selects default chargeback forecasts. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultChargebackForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultChargebackForecast]) -> list[DefaultChargebackForecast]:
        matched: list[DefaultChargebackForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_chargeback_forecasts(
    store: DefaultChargebackForecastStore,
    query: DefaultChargebackForecastQuery,
) -> list[DefaultChargebackForecast]:
    return query.apply(store.list())


class DefaultChargebackForecastModifier(Protocol):
    """One step of the default chargeback forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultChargebackForecast, value: float) -> float: ...


@dataclass
class CapDefaultChargebackForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultChargebackForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultChargebackForecastPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: DefaultChargebackForecast, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentDefaultChargebackForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultChargebackForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultChargebackForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultChargebackForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDefaultChargebackForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultChargebackForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultChargebackForecastEngine:
    """Runs the default chargeback forecast steps in order and keeps a trace of each."""

    steps: list[DefaultChargebackForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultChargebackForecast) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultChargebackForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_chargeback_forecast_engine(flags: Registry) -> DefaultChargebackForecastEngine:
    return DefaultChargebackForecastEngine(
        steps=[CapDefaultChargebackForecastAdjuster(cap=33754.0), DefaultChargebackForecastPriorityOffsetAdjuster(weight=1.96), PercentDefaultChargebackForecastAdjuster(percent=-1.9), TieredDefaultChargebackForecastAdjuster(bounds=[289.0, 7479.0], rates=[1.01, 1.1]), FlaggedDefaultChargebackForecastAdjuster(flags=flags, flag="default-chargeback-forecast-manual", percent=2.1)],
        trace=[],
        floor=2.6,
        ceiling=88479.9,
    )


@dataclass
class DefaultChargebackForecastView:
    """How screens and exports show a default chargeback forecast."""

    code: str
    name_text: str
    description: str
    contact_email_text: str
    column_text: str
    notes: str
    floor_value: str
    retries: str
    job_id: str
    unit: str
    priority: str
    status_label: str


def to_default_chargeback_forecast_view(item: DefaultChargebackForecast) -> DefaultChargebackForecastView:
    return DefaultChargebackForecastView(
        code=truncate(item.code, 64),
        name_text=item.name,
        description=item.description,
        contact_email_text=item.contact_email,
        column_text=item.column,
        notes=truncate(item.notes, 64),
        floor_value=format(item.floor_value, ".2f"),
        retries=str(item.retries),
        job_id=item.job_id,
        unit=item.unit,
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_default_chargeback_forecast_views(
    items: list[DefaultChargebackForecast],
) -> list[DefaultChargebackForecastView]:
    views: list[DefaultChargebackForecastView] = []
    for item in items:
        views.append(to_default_chargeback_forecast_view(item))
    return views


def sum_default_chargeback_forecast_view(view: DefaultChargebackForecastView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_retries = int(view.retries)
    parsed_priority = int(view.priority)
    return parsed_floor_value + float(parsed_retries) + float(parsed_priority)


def probe_default_chargeback_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-chargeback-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def default_chargeback_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_chargeback_forecast_code(code: str) -> str:
    """Puts a default chargeback forecast code in its canonical DCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCF-"):
        return clean
    return f"DCF-{clean.replace(' ', '-')}"


def default_chargeback_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
