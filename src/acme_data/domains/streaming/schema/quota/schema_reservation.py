"""Schema reservations: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.draft.partition_plan_group import PartitionPlanGroup
from acme_data.domains.streaming.partition_plan.draft.rolling_partition_plan_draft import (
    rolling_partition_plan_draft_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SchemaReservationStatus(StrEnum):
    """Where a schema reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SchemaReservation:
    """The record of a schema reservation and its current status."""

    code: str
    title: str
    country: str
    phone: str
    ratio: float
    created_at: int
    drift: float
    watermark: int
    priority: int
    status: SchemaReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaReservationStatus) -> bool:
        match self.status:
            case SchemaReservationStatus.REQUESTED:
                return next_ == SchemaReservationStatus.GRANTED or next_ == SchemaReservationStatus.REVOKED
            case SchemaReservationStatus.GRANTED:
                match next_:
                    case SchemaReservationStatus.EXPIRED:
                        return True
                return False
            case SchemaReservationStatus.REVOKED:
                match next_:
                    case SchemaReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(float(self.priority) - float(self.watermark), 2)

    def copy(self) -> SchemaReservation:
        return SchemaReservation(
            code=self.code,
            title=self.title,
            country=self.country,
            phone=self.phone,
            ratio=self.ratio,
            created_at=self.created_at,
            drift=self.drift,
            watermark=self.watermark,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_schema_reservation(code: str, title: str) -> SchemaReservation:
    """Starts a schema reservation in status requested."""
    return SchemaReservation(
        code=code,
        title=title,
        country="",
        phone="",
        ratio=0.0,
        created_at=0,
        drift=0.0,
        watermark=0,
        priority=0,
        status=SchemaReservationStatus.REQUESTED,
    )


class SchemaReservationRule(Protocol):
    """A rule a schema reservation must pass. Check returns its problems, or none."""

    def check(self, item: SchemaReservation) -> list[str]: ...


@dataclass
class SchemaReservationDriftRangeRule:
    min: float
    max: float

    def check(self, item: SchemaReservation) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaReservationRequiredCodeRule:
    message: str

    def check(self, item: SchemaReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaReservationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: SchemaReservation) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaReservationRatioRangeRule:
    min: float
    max: float

    def check(self, item: SchemaReservation) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class SchemaReservationRequiredCountryRule:
    message: str

    def check(self, item: SchemaReservation) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaReservationRequiredTitleRule:
    message: str

    def check(self, item: SchemaReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaReservationValidator:
    """Runs every rule of a schema reservation."""

    rules: list[SchemaReservationRule]

    def validate(self, item: SchemaReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_reservation_validator() -> SchemaReservationValidator:
    return SchemaReservationValidator(
        rules=[SchemaReservationDriftRangeRule(min=0.8, max=2760.7), SchemaReservationRequiredCodeRule(message="schema reservation needs a value"), SchemaReservationWatermarkRangeRule(min=1000, max=86400), SchemaReservationRatioRangeRule(min=9.9, max=1337.3), SchemaReservationRequiredCountryRule(message="schema reservation needs an entry"), SchemaReservationRequiredTitleRule(message="schema reservation needs an entry")],
    )


class SchemaReservationStore(Protocol):
    """Keeps schema reservations by code."""

    def find(self, code: str) -> SchemaReservation | None: ...

    def save(self, item: SchemaReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaReservation]: ...


@dataclass
class MemorySchemaReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaReservation]
    order: list[str]

    def find(self, code: str) -> SchemaReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaReservation) -> None:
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

    def list(self) -> list[SchemaReservation]:
        out: list[SchemaReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_reservation_store() -> SchemaReservationStore:
    return MemorySchemaReservationStore(items={}, order=[])


@dataclass
class CachedSchemaReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaReservationStore
    entries: dict[str, SchemaReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaReservation]:
        return self.inner.list()


def new_cached_schema_reservation_store(
    inner: MemorySchemaReservationStore,
    ttl: int,
    clock: Clock,
) -> SchemaReservationStore:
    return CachedSchemaReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaReservationQuery:
    """Selects schema reservations. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaReservation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaReservation]) -> list[SchemaReservation]:
        matched: list[SchemaReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_reservations(
    store: SchemaReservationStore,
    query: SchemaReservationQuery,
) -> list[SchemaReservation]:
    return query.apply(store.list())


class SchemaReservationFactor(Protocol):
    """One step of the schema reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaReservation, value: float) -> float: ...


@dataclass
class CountrySchemaReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: SchemaReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSchemaReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSchemaReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSchemaReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SchemaReservationEngine:
    """Runs the schema reservation steps in order and keeps a trace of each."""

    steps: list[SchemaReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SchemaReservation) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[SchemaReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schema_reservation_engine(flags: Registry) -> SchemaReservationEngine:
    return SchemaReservationEngine(
        steps=[CountrySchemaReservationAdjuster(factors={"west": 1.1, "central": 1.17, "online": 0.92}), FlaggedSchemaReservationAdjuster(flags=flags, flag="schema-reservation-strict", percent=4.8), PercentSchemaReservationAdjuster(percent=22.1), TieredSchemaReservationAdjuster(bounds=[3746.0, 3832.0, 7446.0], rates=[1.1, 1.0, 0.93])],
        trace=[],
        floor=3.1,
        ceiling=58306.5,
    )


@dataclass
class SchemaReservationView:
    """How screens and exports show a schema reservation."""

    code: str
    title: str
    country: str
    phone_text: str
    ratio: str
    created_at_text: str
    drift_text: str
    watermark: str
    priority: str
    status_label: str


def to_schema_reservation_view(item: SchemaReservation) -> SchemaReservationView:
    return SchemaReservationView(
        code=item.code,
        title=item.title,
        country=item.country,
        phone_text=item.phone,
        ratio=format(item.ratio, ".2f"),
        created_at_text=str(item.created_at),
        drift_text=format(item.drift, ".2f"),
        watermark=str(item.watermark),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_schema_reservation_views(items: list[SchemaReservation]) -> list[SchemaReservationView]:
    views: list[SchemaReservationView] = []
    for item in items:
        views.append(to_schema_reservation_view(item))
    return views


def sum_schema_reservation_view(view: SchemaReservationView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_created_at = int(view.created_at_text)
    parsed_drift = float(view.drift_text)
    return parsed_ratio + float(parsed_created_at) + parsed_drift


@dataclass
class SchemaReservationService:
    """Moves schema reservations through their life cycle and keeps a journal of what it did."""

    store: SchemaReservationStore
    validator: SchemaReservationValidator
    clock: Clock
    journal: list[str]
    engine: SchemaReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema reservation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schema_reservation_service(
    store: SchemaReservationStore,
    clock: Clock,
    flags: Registry,
) -> SchemaReservationService:
    return SchemaReservationService(
        store=store,
        validator=default_schema_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_reservation_engine(flags),
    )


def schema_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def schema_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_partition_plan_groups_for_reservation(items: list[PartitionPlanGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_schema_reservations_from_group(items: list[PartitionPlanGroup]) -> list[SchemaReservation]:
    out: list[SchemaReservation] = []
    for item in items:
        derived = new_schema_reservation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_schema_reservation(item: SchemaReservation) -> float:
    return rolling_partition_plan_draft_weight(5, True)
