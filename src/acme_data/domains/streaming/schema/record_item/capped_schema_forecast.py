"""Capped schema forecasts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CappedSchemaForecastStatus(StrEnum):
    """Where a capped schema forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedSchemaForecast:
    """A capped schema forecast as the schema team keeps it."""

    code: str
    title: str
    channel: str
    job_id: str
    unit: str
    active: bool
    revision: int
    retries: int
    name: str
    pinned: bool
    status: CappedSchemaForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSchemaForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedSchemaForecastStatus) -> bool:
        match self.status:
            case CappedSchemaForecastStatus.DRAFT:
                return next_ == CappedSchemaForecastStatus.CLOSED
            case CappedSchemaForecastStatus.PENDING:
                match next_:
                    case CappedSchemaForecastStatus.ACTIVE | CappedSchemaForecastStatus.CLOSED:
                        return True
                return False
            case CappedSchemaForecastStatus.ACTIVE:
                return next_ == CappedSchemaForecastStatus.SUSPENDED or next_ == CappedSchemaForecastStatus.CLOSED
            case CappedSchemaForecastStatus.SUSPENDED:
                return next_ == CappedSchemaForecastStatus.CLOSED
        return False

    def move_to(self, next_: CappedSchemaForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped schema forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'capped schema forecast'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.retries) + float(self.revision), 2)

    def copy(self) -> CappedSchemaForecast:
        return CappedSchemaForecast(
            code=self.code,
            title=self.title,
            channel=self.channel,
            job_id=self.job_id,
            unit=self.unit,
            active=self.active,
            revision=self.revision,
            retries=self.retries,
            name=self.name,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_schema_forecast(code: str, title: str) -> CappedSchemaForecast:
    """Starts a capped schema forecast in status draft."""
    return CappedSchemaForecast(
        code=code,
        title=title,
        channel="",
        job_id="",
        unit="",
        active=False,
        revision=0,
        retries=0,
        name="",
        pinned=False,
        status=CappedSchemaForecastStatus.DRAFT,
    )


class CappedSchemaForecastRule(Protocol):
    """A rule a capped schema forecast must pass. Check returns its problems, or none."""

    def check(self, item: CappedSchemaForecast) -> list[str]: ...


@dataclass
class CappedSchemaForecastChannelLengthRule:
    max_length: int

    def check(self, item: CappedSchemaForecast) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSchemaForecastAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: CappedSchemaForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is above maximum"]
        return []


@dataclass
class CappedSchemaForecastTitleLengthRule:
    max_length: int

    def check(self, item: CappedSchemaForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSchemaForecastRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CappedSchemaForecast) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedSchemaForecastJobIdLengthRule:
    max_length: int

    def check(self, item: CappedSchemaForecast) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSchemaForecastValidator:
    """Runs every rule of a capped schema forecast."""

    rules: list[CappedSchemaForecastRule]

    def validate(self, item: CappedSchemaForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedSchemaForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSchemaForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_schema_forecast_validator() -> CappedSchemaForecastValidator:
    return CappedSchemaForecastValidator(
        rules=[CappedSchemaForecastChannelLengthRule(max_length=1000), CappedSchemaForecastAllowedJobIdRule(allowed=["default"]), CappedSchemaForecastTitleLengthRule(max_length=120), CappedSchemaForecastRevisionRangeRule(min=32, max=3600), CappedSchemaForecastJobIdLengthRule(max_length=120)],
    )


class CappedSchemaForecastStore(Protocol):
    """Keeps capped schema forecasts by code."""

    def find(self, code: str) -> CappedSchemaForecast | None: ...

    def save(self, item: CappedSchemaForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSchemaForecast]: ...


@dataclass
class MemoryCappedSchemaForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSchemaForecast]
    order: list[str]

    def find(self, code: str) -> CappedSchemaForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSchemaForecast) -> None:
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

    def list(self) -> list[CappedSchemaForecast]:
        out: list[CappedSchemaForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_schema_forecast_store() -> CappedSchemaForecastStore:
    return MemoryCappedSchemaForecastStore(items={}, order=[])


@dataclass
class CachedCappedSchemaForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSchemaForecastStore
    entries: dict[str, CappedSchemaForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSchemaForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSchemaForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSchemaForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSchemaForecast]:
        return self.inner.list()


def new_cached_capped_schema_forecast_store(
    inner: MemoryCappedSchemaForecastStore,
    ttl: int,
    clock: Clock,
) -> CappedSchemaForecastStore:
    return CachedCappedSchemaForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSchemaForecastQuery:
    """Selects capped schema forecasts. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSchemaForecast) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSchemaForecast]) -> list[CappedSchemaForecast]:
        matched: list[CappedSchemaForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_schema_forecasts(
    store: CappedSchemaForecastStore,
    query: CappedSchemaForecastQuery,
) -> list[CappedSchemaForecast]:
    return query.apply(store.list())


class CappedSchemaForecastAdjuster(Protocol):
    """One step of the capped schema forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSchemaForecast, value: float) -> float: ...


@dataclass
class PercentCappedSchemaForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedSchemaForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedSchemaForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedSchemaForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedSchemaForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedSchemaForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCappedSchemaForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedSchemaForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelCappedSchemaForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CappedSchemaForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedSchemaForecastEngine:
    """Runs the capped schema forecast steps in order and keeps a trace of each."""

    steps: list[CappedSchemaForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedSchemaForecast) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedSchemaForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_schema_forecast_engine() -> CappedSchemaForecastEngine:
    return CappedSchemaForecastEngine(
        steps=[PercentCappedSchemaForecastAdjuster(percent=-10.7), RoundingCappedSchemaForecastAdjuster(step=0.1), CapCappedSchemaForecastAdjuster(cap=25759.0), MinimumCappedSchemaForecastAdjuster(minimum=7.0), ChannelCappedSchemaForecastAdjuster(factors={"retail": 0.91, "online": 0.86})],
        trace=[],
        floor=2.1,
        ceiling=22792.9,
    )


@dataclass
class CappedSchemaForecastView:
    """How screens and exports show a capped schema forecast."""

    code: str
    title_text: str
    channel_text: str
    job_id: str
    unit_text: str
    active: str
    revision: str
    retries: str
    name: str
    pinned_text: str
    status_label: str


def to_capped_schema_forecast_view(item: CappedSchemaForecast) -> CappedSchemaForecastView:
    return CappedSchemaForecastView(
        code=item.code,
        title_text=truncate(item.title, 40),
        channel_text=item.channel,
        job_id=item.job_id,
        unit_text=item.unit,
        active=f"{item.active}",
        revision=str(item.revision),
        retries=str(item.retries),
        name=item.name,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_schema_forecast_views(items: list[CappedSchemaForecast]) -> list[CappedSchemaForecastView]:
    views: list[CappedSchemaForecastView] = []
    for item in items:
        views.append(to_capped_schema_forecast_view(item))
    return views


def sum_capped_schema_forecast_view(view: CappedSchemaForecastView) -> float:
    parsed_revision = int(view.revision)
    parsed_retries = int(view.retries)
    return float(parsed_revision) + float(parsed_retries)


@dataclass
class CappedSchemaForecastManager:
    """Moves capped schema forecasts through their life cycle and keeps a journal of what it did."""

    store: CappedSchemaForecastStore
    validator: CappedSchemaForecastValidator
    clock: Clock
    journal: list[str]
    engine: CappedSchemaForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedSchemaForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedSchemaForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema forecast {code} not found")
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


def new_capped_schema_forecast_manager(
    store: CappedSchemaForecastStore,
    clock: Clock,
) -> CappedSchemaForecastManager:
    return CappedSchemaForecastManager(
        store=store,
        validator=default_capped_schema_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_schema_forecast_engine(),
    )


def capped_schema_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def capped_schema_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_schema_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_capped_schema_forecast(score: float) -> str:
    """Names the band a capped schema forecast score falls in."""
    if score < 16.5:
        return "elevated"
    if score < 50.7:
        return "minimal"
    return "high"
