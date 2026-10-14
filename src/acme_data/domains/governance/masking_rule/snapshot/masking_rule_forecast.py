"""Masking rule forecasts: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class MaskingRuleForecastStatus(StrEnum):
    """Where a masking rule forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRuleForecast:
    """One masking rule forecast, with what the planners need to act on it."""

    code: str
    label: str
    rate: float
    category: str
    minimum: float
    sequence: int
    contact_email: str
    name: str
    status: MaskingRuleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleForecastStatus) -> bool:
        match self.status:
            case MaskingRuleForecastStatus.DRAFT:
                return next_ == MaskingRuleForecastStatus.CLOSED
            case MaskingRuleForecastStatus.PENDING:
                return next_ == MaskingRuleForecastStatus.ACTIVE or next_ == MaskingRuleForecastStatus.CLOSED
            case MaskingRuleForecastStatus.ACTIVE:
                match next_:
                    case MaskingRuleForecastStatus.SUSPENDED | MaskingRuleForecastStatus.CLOSED:
                        return True
                return False
            case MaskingRuleForecastStatus.SUSPENDED:
                return next_ == MaskingRuleForecastStatus.CLOSED
        return False

    def move_to(self, next_: MaskingRuleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'masking rule forecast'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.rate - float(self.sequence), 2)

    def copy(self) -> MaskingRuleForecast:
        return MaskingRuleForecast(
            code=self.code,
            label=self.label,
            rate=self.rate,
            category=self.category,
            minimum=self.minimum,
            sequence=self.sequence,
            contact_email=self.contact_email,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_masking_rule_forecast(code: str, label: str) -> MaskingRuleForecast:
    """Starts a masking rule forecast in status draft."""
    return MaskingRuleForecast(
        code=code,
        label=label,
        rate=0.0,
        category="",
        minimum=0.0,
        sequence=0,
        contact_email="",
        name="",
        status=MaskingRuleForecastStatus.DRAFT,
    )


class MaskingRuleForecastStore(Protocol):
    """Keeps masking rule forecasts by code."""

    def find(self, code: str) -> MaskingRuleForecast | None: ...

    def save(self, item: MaskingRuleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleForecast]: ...


@dataclass
class MemoryMaskingRuleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleForecast]
    order: list[str]

    def find(self, code: str) -> MaskingRuleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleForecast) -> None:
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

    def list(self) -> list[MaskingRuleForecast]:
        out: list[MaskingRuleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_forecast_store() -> MaskingRuleForecastStore:
    return MemoryMaskingRuleForecastStore(items={}, order=[])


@dataclass
class CachedMaskingRuleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleForecastStore
    entries: dict[str, MaskingRuleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleForecast]:
        return self.inner.list()


def new_cached_masking_rule_forecast_store(
    inner: MemoryMaskingRuleForecastStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleForecastStore:
    return CachedMaskingRuleForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleForecastQuery:
    """Selects masking rule forecasts. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleForecast) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleForecast]) -> list[MaskingRuleForecast]:
        matched: list[MaskingRuleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_forecasts(
    store: MaskingRuleForecastStore,
    query: MaskingRuleForecastQuery,
) -> list[MaskingRuleForecast]:
    return query.apply(store.list())


class MaskingRuleForecastFactor(Protocol):
    """One step of the masking rule forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleForecast, value: float) -> float: ...


@dataclass
class CapMaskingRuleForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MaskingRuleForecastMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: MaskingRuleForecast, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class RoundingMaskingRuleForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryMaskingRuleForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: MaskingRuleForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMaskingRuleForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedMaskingRuleForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRuleForecastEngine:
    """Runs the masking rule forecast steps in order and keeps a trace of each."""

    steps: list[MaskingRuleForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MaskingRuleForecast) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[MaskingRuleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_masking_rule_forecast_engine(flags: Registry) -> MaskingRuleForecastEngine:
    return MaskingRuleForecastEngine(
        steps=[CapMaskingRuleForecastAdjuster(cap=1218.0), MaskingRuleForecastMinimumOffsetAdjuster(weight=0.99), RoundingMaskingRuleForecastAdjuster(step=0.5), CategoryMaskingRuleForecastAdjuster(factors={"west": 1.39}), TieredMaskingRuleForecastAdjuster(bounds=[2765.0, 2772.0, 6569.0], rates=[0.95, 1.01, 1.04]), FlaggedMaskingRuleForecastAdjuster(flags=flags, flag="masking-rule-forecast-lenient", percent=2.9)],
        trace=[],
        floor=1.3,
        ceiling=55964.7,
    )


def normalize_masking_rule_forecast_code(code: str) -> str:
    """Puts a masking rule forecast code in its canonical MRF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRF-"):
        return clean
    return f"MRF-{clean.replace(' ', '-')}"


def classify_masking_rule_forecast(score: float) -> str:
    """Names the band a masking rule forecast score falls in."""
    if score < 11.0:
        return "critical"
    if score < 69.0:
        return "minimal"
    return "watch"


def masking_rule_forecast_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
