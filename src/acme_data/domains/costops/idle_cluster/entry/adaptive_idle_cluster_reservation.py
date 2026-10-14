"""Adaptive idle cluster reservations: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.snapshot.default_query_cost_slot import (
    DefaultQueryCostSlot,
    normalize_default_query_cost_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveIdleClusterReservationStatus(StrEnum):
    """Where a adaptive idle cluster reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveIdleClusterReservation:
    """A adaptive idle cluster reservation as the idle cluster team keeps it."""

    code: str
    name: str
    priority: int
    unit: str
    ratio: float
    country: str
    pinned: bool
    currency: str
    checksum: str
    timezone: str
    score: float
    status: AdaptiveIdleClusterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveIdleClusterReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveIdleClusterReservationStatus) -> bool:
        match self.status:
            case AdaptiveIdleClusterReservationStatus.REQUESTED:
                return next_ == AdaptiveIdleClusterReservationStatus.GRANTED or next_ == AdaptiveIdleClusterReservationStatus.REVOKED
            case AdaptiveIdleClusterReservationStatus.GRANTED:
                match next_:
                    case AdaptiveIdleClusterReservationStatus.REVOKED | AdaptiveIdleClusterReservationStatus.EXPIRED:
                        return True
                return False
            case AdaptiveIdleClusterReservationStatus.REVOKED:
                match next_:
                    case AdaptiveIdleClusterReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveIdleClusterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive idle cluster reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(float(self.priority) - self.ratio, 2)

    def copy(self) -> AdaptiveIdleClusterReservation:
        return AdaptiveIdleClusterReservation(
            code=self.code,
            name=self.name,
            priority=self.priority,
            unit=self.unit,
            ratio=self.ratio,
            country=self.country,
            pinned=self.pinned,
            currency=self.currency,
            checksum=self.checksum,
            timezone=self.timezone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_idle_cluster_reservation(code: str, name: str) -> AdaptiveIdleClusterReservation:
    """Starts a adaptive idle cluster reservation in status requested."""
    return AdaptiveIdleClusterReservation(
        code=code,
        name=name,
        priority=0,
        unit="",
        ratio=0.0,
        country="",
        pinned=False,
        currency="",
        checksum="",
        timezone="",
        score=0.0,
        status=AdaptiveIdleClusterReservationStatus.REQUESTED,
    )


class AdaptiveIdleClusterReservationRule(Protocol):
    """A rule a adaptive idle cluster reservation must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveIdleClusterReservation) -> list[str]: ...


@dataclass
class AdaptiveIdleClusterReservationAllowedCountryRule:
    allowed: list[str]

    def check(self, item: AdaptiveIdleClusterReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is expired"]
        return []


@dataclass
class AdaptiveIdleClusterReservationRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveIdleClusterReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIdleClusterReservationCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveIdleClusterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIdleClusterReservationPinnedGuardRule:
    limit: int

    def check(self, item: AdaptiveIdleClusterReservation) -> list[str]:
        if item.pinned and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while pinned"]
        return []


@dataclass
class AdaptiveIdleClusterReservationValidator:
    """Runs every rule of a adaptive idle cluster reservation."""

    rules: list[AdaptiveIdleClusterReservationRule]

    def validate(self, item: AdaptiveIdleClusterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveIdleClusterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveIdleClusterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_idle_cluster_reservation_validator() -> AdaptiveIdleClusterReservationValidator:
    return AdaptiveIdleClusterReservationValidator(
        rules=[AdaptiveIdleClusterReservationAllowedCountryRule(allowed=["strict"]), AdaptiveIdleClusterReservationRequiredCodeRule(message="adaptive idle cluster reservation needs this field"), AdaptiveIdleClusterReservationCodeLengthRule(max_length=1000), AdaptiveIdleClusterReservationPinnedGuardRule(limit=86400)],
    )


class AdaptiveIdleClusterReservationStore(Protocol):
    """Keeps adaptive idle cluster reservations by code."""

    def find(self, code: str) -> AdaptiveIdleClusterReservation | None: ...

    def save(self, item: AdaptiveIdleClusterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveIdleClusterReservation]: ...


@dataclass
class MemoryAdaptiveIdleClusterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveIdleClusterReservation]
    order: list[str]

    def find(self, code: str) -> AdaptiveIdleClusterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveIdleClusterReservation) -> None:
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

    def list(self) -> list[AdaptiveIdleClusterReservation]:
        out: list[AdaptiveIdleClusterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_idle_cluster_reservation_store() -> AdaptiveIdleClusterReservationStore:
    return MemoryAdaptiveIdleClusterReservationStore(items={}, order=[])


@dataclass
class CachedAdaptiveIdleClusterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveIdleClusterReservationStore
    entries: dict[str, AdaptiveIdleClusterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveIdleClusterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveIdleClusterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveIdleClusterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveIdleClusterReservation]:
        return self.inner.list()


def new_cached_adaptive_idle_cluster_reservation_store(
    inner: MemoryAdaptiveIdleClusterReservationStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveIdleClusterReservationStore:
    return CachedAdaptiveIdleClusterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveIdleClusterReservationQuery:
    """Selects adaptive idle cluster reservations. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveIdleClusterReservation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveIdleClusterReservation]) -> list[AdaptiveIdleClusterReservation]:
        matched: list[AdaptiveIdleClusterReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_idle_cluster_reservations(
    store: AdaptiveIdleClusterReservationStore,
    query: AdaptiveIdleClusterReservationQuery,
) -> list[AdaptiveIdleClusterReservation]:
    return query.apply(store.list())


class AdaptiveIdleClusterReservationStep(Protocol):
    """One step of the adaptive idle cluster reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveIdleClusterReservation, value: float) -> float: ...


@dataclass
class AdaptiveIdleClusterReservationRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: AdaptiveIdleClusterReservation, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class UnitAdaptiveIdleClusterReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AdaptiveIdleClusterReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveIdleClusterReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveIdleClusterReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveIdleClusterReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveIdleClusterReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveIdleClusterReservationEngine:
    """Runs the adaptive idle cluster reservation steps in order and keeps a trace of each."""

    steps: list[AdaptiveIdleClusterReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveIdleClusterReservation) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveIdleClusterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_idle_cluster_reservation_engine() -> AdaptiveIdleClusterReservationEngine:
    return AdaptiveIdleClusterReservationEngine(
        steps=[AdaptiveIdleClusterReservationRatioOffsetAdjuster(weight=0.03), UnitAdaptiveIdleClusterReservationAdjuster(factors={"central": 1.26, "west": 0.92, "online": 0.95}), RoundingAdaptiveIdleClusterReservationAdjuster(step=5.0), MinimumAdaptiveIdleClusterReservationAdjuster(minimum=14.4)],
        trace=[],
        floor=0.4,
        ceiling=89807.1,
    )


@dataclass
class AdaptiveIdleClusterReservationView:
    """How screens and exports show a adaptive idle cluster reservation."""

    code: str
    name: str
    priority_text: str
    unit_text: str
    ratio: str
    country: str
    pinned: str
    currency: str
    checksum_text: str
    timezone: str
    score: str
    status_label: str


def to_adaptive_idle_cluster_reservation_view(
    item: AdaptiveIdleClusterReservation,
) -> AdaptiveIdleClusterReservationView:
    return AdaptiveIdleClusterReservationView(
        code=item.code,
        name=item.name,
        priority_text=str(item.priority),
        unit_text=item.unit,
        ratio=format(item.ratio, ".2f"),
        country=item.country,
        pinned=f"{item.pinned}",
        currency=truncate(item.currency, 80),
        checksum_text=item.checksum,
        timezone=truncate(item.timezone, 64),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_idle_cluster_reservation_views(
    items: list[AdaptiveIdleClusterReservation],
) -> list[AdaptiveIdleClusterReservationView]:
    views: list[AdaptiveIdleClusterReservationView] = []
    for item in items:
        views.append(to_adaptive_idle_cluster_reservation_view(item))
    return views


def sum_adaptive_idle_cluster_reservation_view(view: AdaptiveIdleClusterReservationView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_ratio = float(view.ratio)
    parsed_score = float(view.score)
    return float(parsed_priority) + parsed_ratio + parsed_score


@dataclass
class AdaptiveIdleClusterReservationService:
    """Moves adaptive idle cluster reservations through their life cycle and keeps a journal of what it did."""

    store: AdaptiveIdleClusterReservationStore
    validator: AdaptiveIdleClusterReservationValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveIdleClusterReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveIdleClusterReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveIdleClusterReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster reservation {code} not found")
        result = self.engine.run(item)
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


def new_adaptive_idle_cluster_reservation_service(
    store: AdaptiveIdleClusterReservationStore,
    clock: Clock,
) -> AdaptiveIdleClusterReservationService:
    return AdaptiveIdleClusterReservationService(
        store=store,
        validator=default_adaptive_idle_cluster_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_idle_cluster_reservation_engine(),
    )


def adaptive_idle_cluster_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_idle_cluster_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_idle_cluster_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_default_query_cost_slots_for_reservation(items: list[DefaultQueryCostSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_adaptive_idle_cluster_reservations_from_slot(
    items: list[DefaultQueryCostSlot],
) -> list[AdaptiveIdleClusterReservation]:
    out: list[AdaptiveIdleClusterReservation] = []
    for item in items:
        derived = new_adaptive_idle_cluster_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_adaptive_idle_cluster_reservation(item: AdaptiveIdleClusterReservation) -> str:
    return normalize_default_query_cost_slot_code(item.code)
