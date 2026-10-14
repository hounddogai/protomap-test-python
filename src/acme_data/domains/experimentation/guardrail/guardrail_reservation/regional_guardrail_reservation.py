"""Regional guardrail reservations: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalGuardrailReservationStatus(StrEnum):
    """Where a regional guardrail reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalGuardrailReservation:
    """A regional guardrail reservation. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    country: str
    grace_days: int
    status: RegionalGuardrailReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGuardrailReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalGuardrailReservationStatus) -> bool:
        match self.status:
            case RegionalGuardrailReservationStatus.IDLE:
                match next_:
                    case RegionalGuardrailReservationStatus.WARMING | RegionalGuardrailReservationStatus.READY:
                        return True
                return False
            case RegionalGuardrailReservationStatus.WARMING:
                return next_ == RegionalGuardrailReservationStatus.READY
            case RegionalGuardrailReservationStatus.READY:
                return next_ == RegionalGuardrailReservationStatus.DRAINING or next_ == RegionalGuardrailReservationStatus.STOPPED
            case RegionalGuardrailReservationStatus.DRAINING:
                match next_:
                    case RegionalGuardrailReservationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalGuardrailReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional guardrail reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(float(self.starts_at) - float(self.grace_days), 2)

    def copy(self) -> RegionalGuardrailReservation:
        return RegionalGuardrailReservation(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            country=self.country,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_guardrail_reservation(code: str, label: str) -> RegionalGuardrailReservation:
    """Starts a regional guardrail reservation in status idle."""
    return RegionalGuardrailReservation(
        code=code,
        label=label,
        starts_at=0,
        country="",
        grace_days=0,
        status=RegionalGuardrailReservationStatus.IDLE,
    )


class RegionalGuardrailReservationRule(Protocol):
    """A rule a regional guardrail reservation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGuardrailReservation) -> list[str]: ...


@dataclass
class RegionalGuardrailReservationRequiredCountryRule:
    message: str

    def check(self, item: RegionalGuardrailReservation) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailReservationLabelLengthRule:
    max_length: int

    def check(self, item: RegionalGuardrailReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGuardrailReservationRequiredLabelRule:
    message: str

    def check(self, item: RegionalGuardrailReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailReservationRequiredCodeRule:
    message: str

    def check(self, item: RegionalGuardrailReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailReservationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalGuardrailReservation) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalGuardrailReservationValidator:
    """Runs every rule of a regional guardrail reservation."""

    rules: list[RegionalGuardrailReservationRule]

    def validate(self, item: RegionalGuardrailReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalGuardrailReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGuardrailReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_guardrail_reservation_validator() -> RegionalGuardrailReservationValidator:
    return RegionalGuardrailReservationValidator(
        rules=[RegionalGuardrailReservationRequiredCountryRule(message="regional guardrail reservation needs this field"), RegionalGuardrailReservationLabelLengthRule(max_length=3600), RegionalGuardrailReservationRequiredLabelRule(message="regional guardrail reservation needs this field"), RegionalGuardrailReservationRequiredCodeRule(message="regional guardrail reservation needs this field"), RegionalGuardrailReservationStartsAtRangeRule(min=64, max=255)],
    )


class RegionalGuardrailReservationStore(Protocol):
    """Keeps regional guardrail reservations by code."""

    def find(self, code: str) -> RegionalGuardrailReservation | None: ...

    def save(self, item: RegionalGuardrailReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalGuardrailReservation]: ...


@dataclass
class MemoryRegionalGuardrailReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalGuardrailReservation]
    order: list[str]

    def find(self, code: str) -> RegionalGuardrailReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalGuardrailReservation) -> None:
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

    def list(self) -> list[RegionalGuardrailReservation]:
        out: list[RegionalGuardrailReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_guardrail_reservation_store() -> RegionalGuardrailReservationStore:
    return MemoryRegionalGuardrailReservationStore(items={}, order=[])


@dataclass
class CachedRegionalGuardrailReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalGuardrailReservationStore
    entries: dict[str, RegionalGuardrailReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalGuardrailReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalGuardrailReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalGuardrailReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalGuardrailReservation]:
        return self.inner.list()


def new_cached_regional_guardrail_reservation_store(
    inner: MemoryRegionalGuardrailReservationStore,
    ttl: int,
    clock: Clock,
) -> RegionalGuardrailReservationStore:
    return CachedRegionalGuardrailReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalGuardrailReservationQuery:
    """Selects regional guardrail reservations. Empty fields match all."""

    country: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalGuardrailReservation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalGuardrailReservation]) -> list[RegionalGuardrailReservation]:
        matched: list[RegionalGuardrailReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_guardrail_reservations(
    store: RegionalGuardrailReservationStore,
    query: RegionalGuardrailReservationQuery,
) -> list[RegionalGuardrailReservation]:
    return query.apply(store.list())


class RegionalGuardrailReservationFactor(Protocol):
    """One step of the regional guardrail reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGuardrailReservation, value: float) -> float: ...


@dataclass
class RegionalGuardrailReservationStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: RegionalGuardrailReservation, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class PercentRegionalGuardrailReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalGuardrailReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalGuardrailReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalGuardrailReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryRegionalGuardrailReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RegionalGuardrailReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalGuardrailReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalGuardrailReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalGuardrailReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalGuardrailReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalGuardrailReservationEngine:
    """Runs the regional guardrail reservation steps in order and keeps a trace of each."""

    steps: list[RegionalGuardrailReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalGuardrailReservation) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalGuardrailReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_guardrail_reservation_engine(flags: Registry) -> RegionalGuardrailReservationEngine:
    return RegionalGuardrailReservationEngine(
        steps=[RegionalGuardrailReservationStartsAtOffsetAdjuster(weight=0.24), PercentRegionalGuardrailReservationAdjuster(percent=15.9), CapRegionalGuardrailReservationAdjuster(cap=14725.0), CountryRegionalGuardrailReservationAdjuster(factors={"west": 0.89, "central": 1.04, "online": 1.37}), FlaggedRegionalGuardrailReservationAdjuster(flags=flags, flag="regional-guardrail-reservation-fallback", percent=5.5), MinimumRegionalGuardrailReservationAdjuster(minimum=0.0)],
        trace=[],
        floor=0.1,
        ceiling=45318.5,
    )


@dataclass
class RegionalGuardrailReservationView:
    """How screens and exports show a regional guardrail reservation."""

    code: str
    label: str
    starts_at: str
    country_text: str
    grace_days: str
    status_label: str


def to_regional_guardrail_reservation_view(item: RegionalGuardrailReservation) -> RegionalGuardrailReservationView:
    return RegionalGuardrailReservationView(
        code=truncate(item.code, 80),
        label=item.label,
        starts_at=str(item.starts_at),
        country_text=item.country,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_regional_guardrail_reservation_views(
    items: list[RegionalGuardrailReservation],
) -> list[RegionalGuardrailReservationView]:
    views: list[RegionalGuardrailReservationView] = []
    for item in items:
        views.append(to_regional_guardrail_reservation_view(item))
    return views


def sum_regional_guardrail_reservation_view(view: RegionalGuardrailReservationView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_starts_at) + float(parsed_grace_days)


def regional_guardrail_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_guardrail_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_regional_guardrail_reservation_code(code: str) -> str:
    """Puts a regional guardrail reservation code in its canonical RGR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RGR-"):
        return clean
    return f"RGR-{clean.replace(' ', '-')}"


def classify_regional_guardrail_reservation(score: float) -> str:
    """Names the band a regional guardrail reservation score falls in."""
    if score < 6.6:
        return "high"
    if score < 26.1:
        return "ok"
    if score < 56.9:
        return "watch"
    if score < 84.2:
        return "low"
    return "elevated"
