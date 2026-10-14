"""Pending query plan reservations: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_notice.cache_entry_request import CacheEntryRequest
from acme_data.domains.semantic.cache_entry.entry_notice.legacy_cache_entry_notice import (
    legacy_cache_entry_notice_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingQueryPlanReservationStatus(StrEnum):
    """Where a pending query plan reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingQueryPlanReservation:
    """One pending query plan reservation, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    maximum: float
    notes: str
    attributes: dict[str, str]
    sequence: int
    floor_value: float
    watermark: int
    cost: float
    status: PendingQueryPlanReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanReservationStatus) -> bool:
        match self.status:
            case PendingQueryPlanReservationStatus.OPEN:
                match next_:
                    case PendingQueryPlanReservationStatus.IN_REVIEW:
                        return True
                return False
            case PendingQueryPlanReservationStatus.IN_REVIEW:
                match next_:
                    case PendingQueryPlanReservationStatus.ARCHIVED:
                        return True
                return False
            case PendingQueryPlanReservationStatus.RESOLVED:
                match next_:
                    case PendingQueryPlanReservationStatus.ARCHIVED:
                        return True
                return False
            case PendingQueryPlanReservationStatus.REOPENED:
                return next_ == PendingQueryPlanReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingQueryPlanReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(self.maximum * self.floor_value, 2)

    def copy(self) -> PendingQueryPlanReservation:
        return PendingQueryPlanReservation(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            maximum=self.maximum,
            notes=self.notes,
            attributes=self.attributes,
            sequence=self.sequence,
            floor_value=self.floor_value,
            watermark=self.watermark,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_query_plan_reservation(code: str, name: str) -> PendingQueryPlanReservation:
    """Starts a pending query plan reservation in status open."""
    return PendingQueryPlanReservation(
        code=code,
        name=name,
        feature_name="",
        maximum=0.0,
        notes="",
        attributes={},
        sequence=0,
        floor_value=0.0,
        watermark=0,
        cost=0.0,
        status=PendingQueryPlanReservationStatus.OPEN,
    )


class PendingQueryPlanReservationRule(Protocol):
    """A rule a pending query plan reservation must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanReservation) -> list[str]: ...


@dataclass
class PendingQueryPlanReservationRequiredFeatureNameRule:
    message: str

    def check(self, item: PendingQueryPlanReservation) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanReservationAllowedNotesRule:
    allowed: list[str]

    def check(self, item: PendingQueryPlanReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is blocked"]
        return []


@dataclass
class PendingQueryPlanReservationFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PendingQueryPlanReservation) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingQueryPlanReservationRequiredNotesRule:
    message: str

    def check(self, item: PendingQueryPlanReservation) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanReservationNameLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanReservationValidator:
    """Runs every rule of a pending query plan reservation."""

    rules: list[PendingQueryPlanReservationRule]

    def validate(self, item: PendingQueryPlanReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingQueryPlanReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_reservation_validator() -> PendingQueryPlanReservationValidator:
    return PendingQueryPlanReservationValidator(
        rules=[PendingQueryPlanReservationRequiredFeatureNameRule(message="pending query plan reservation needs this field"), PendingQueryPlanReservationAllowedNotesRule(allowed=["global"]), PendingQueryPlanReservationFloorValueRangeRule(min=6.3, max=2849.7), PendingQueryPlanReservationRequiredNotesRule(message="pending query plan reservation needs this field"), PendingQueryPlanReservationNameLengthRule(max_length=64)],
    )


class PendingQueryPlanReservationStore(Protocol):
    """Keeps pending query plan reservations by code."""

    def find(self, code: str) -> PendingQueryPlanReservation | None: ...

    def save(self, item: PendingQueryPlanReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanReservation]: ...


@dataclass
class MemoryPendingQueryPlanReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanReservation]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanReservation) -> None:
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

    def list(self) -> list[PendingQueryPlanReservation]:
        out: list[PendingQueryPlanReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_reservation_store() -> PendingQueryPlanReservationStore:
    return MemoryPendingQueryPlanReservationStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanReservationStore
    entries: dict[str, PendingQueryPlanReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanReservation]:
        return self.inner.list()


def new_cached_pending_query_plan_reservation_store(
    inner: MemoryPendingQueryPlanReservationStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanReservationStore:
    return CachedPendingQueryPlanReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanReservationQuery:
    """Selects pending query plan reservations. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanReservation]) -> list[PendingQueryPlanReservation]:
        matched: list[PendingQueryPlanReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_reservations(
    store: PendingQueryPlanReservationStore,
    query: PendingQueryPlanReservationQuery,
) -> list[PendingQueryPlanReservation]:
    return query.apply(store.list())


class PendingQueryPlanReservationStep(Protocol):
    """One step of the pending query plan reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryPlanReservation, value: float) -> float: ...


@dataclass
class TieredPendingQueryPlanReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingQueryPlanReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingQueryPlanReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingQueryPlanReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingQueryPlanReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingQueryPlanReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NamePendingQueryPlanReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingQueryPlanReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingQueryPlanReservationEngine:
    """Runs the pending query plan reservation steps in order and keeps a trace of each."""

    steps: list[PendingQueryPlanReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingQueryPlanReservation) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingQueryPlanReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_query_plan_reservation_engine() -> PendingQueryPlanReservationEngine:
    return PendingQueryPlanReservationEngine(
        steps=[TieredPendingQueryPlanReservationAdjuster(bounds=[1403.0, 6350.0, 9602.0], rates=[1.17, 0.85, 0.94]), CapPendingQueryPlanReservationAdjuster(cap=16525.0), RoundingPendingQueryPlanReservationAdjuster(step=0.25), NamePendingQueryPlanReservationAdjuster(factors={"online": 0.81, "central": 1.16})],
        trace=[],
        floor=2.6,
        ceiling=82124.4,
    )


@dataclass
class PendingQueryPlanReservationService:
    """Moves pending query plan reservations through their life cycle and keeps a journal of what it did."""

    store: PendingQueryPlanReservationStore
    validator: PendingQueryPlanReservationValidator
    clock: Clock
    journal: list[str]
    engine: PendingQueryPlanReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryPlanReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryPlanReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan reservation {code} not found")
        result = self.engine.price(item)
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


def new_pending_query_plan_reservation_service(
    store: PendingQueryPlanReservationStore,
    clock: Clock,
) -> PendingQueryPlanReservationService:
    return PendingQueryPlanReservationService(
        store=store,
        validator=default_pending_query_plan_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_query_plan_reservation_engine(),
    )


def pending_query_plan_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def pending_query_plan_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_pending_query_plan_reservation(score: float) -> str:
    """Names the band a pending query plan reservation score falls in."""
    if score < 11.7:
        return "high"
    if score < 31.5:
        return "minimal"
    return "elevated"


def probe_pending_query_plan_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-query-plan-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cache_entry_requests_for_reservation(items: list[CacheEntryRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_pending_query_plan_reservations_from_request(
    items: list[CacheEntryRequest],
) -> list[PendingQueryPlanReservation]:
    out: list[PendingQueryPlanReservation] = []
    for item in items:
        derived = new_pending_query_plan_reservation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_pending_query_plan_reservation(item: PendingQueryPlanReservation) -> float:
    return legacy_cache_entry_notice_weight(5, True)
