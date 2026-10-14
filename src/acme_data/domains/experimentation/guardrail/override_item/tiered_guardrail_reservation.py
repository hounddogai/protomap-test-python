"""Tiered guardrail reservations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredGuardrailReservationStatus(StrEnum):
    """Where a tiered guardrail reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredGuardrailReservation:
    """A tiered guardrail reservation. Its code is unique within a tenant."""

    code: str
    label: str
    ceiling: float
    unit: str
    rate: float
    watermark: int
    quantity: int
    null_ratio: float
    attributes: dict[str, str]
    status: TieredGuardrailReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailReservationStatus) -> bool:
        match self.status:
            case TieredGuardrailReservationStatus.DRAFT:
                match next_:
                    case TieredGuardrailReservationStatus.PENDING:
                        return True
                return False
            case TieredGuardrailReservationStatus.PENDING:
                return next_ == TieredGuardrailReservationStatus.ACTIVE or next_ == TieredGuardrailReservationStatus.SUSPENDED
            case TieredGuardrailReservationStatus.ACTIVE:
                match next_:
                    case TieredGuardrailReservationStatus.SUSPENDED | TieredGuardrailReservationStatus.CLOSED:
                        return True
                return False
            case TieredGuardrailReservationStatus.SUSPENDED:
                return next_ == TieredGuardrailReservationStatus.CLOSED
        return False

    def move_to(self, next_: TieredGuardrailReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(self.rate + self.ceiling, 2)

    def copy(self) -> TieredGuardrailReservation:
        return TieredGuardrailReservation(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            unit=self.unit,
            rate=self.rate,
            watermark=self.watermark,
            quantity=self.quantity,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_guardrail_reservation(code: str, label: str) -> TieredGuardrailReservation:
    """Starts a tiered guardrail reservation in status draft."""
    return TieredGuardrailReservation(
        code=code,
        label=label,
        ceiling=0.0,
        unit="",
        rate=0.0,
        watermark=0,
        quantity=0,
        null_ratio=0.0,
        attributes={},
        status=TieredGuardrailReservationStatus.DRAFT,
    )


class TieredGuardrailReservationRule(Protocol):
    """A rule a tiered guardrail reservation must pass. Check returns its problems, or none."""

    def check(self, item: TieredGuardrailReservation) -> list[str]: ...


@dataclass
class TieredGuardrailReservationRequiredLabelRule:
    message: str

    def check(self, item: TieredGuardrailReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailReservationQuantityRangeRule:
    min: int
    max: int

    def check(self, item: TieredGuardrailReservation) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class TieredGuardrailReservationLabelLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailReservationUnitLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailReservation) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailReservationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: TieredGuardrailReservation) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class TieredGuardrailReservationRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredGuardrailReservation) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class TieredGuardrailReservationValidator:
    """Runs every rule of a tiered guardrail reservation."""

    rules: list[TieredGuardrailReservationRule]

    def validate(self, item: TieredGuardrailReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredGuardrailReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGuardrailReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_guardrail_reservation_validator() -> TieredGuardrailReservationValidator:
    return TieredGuardrailReservationValidator(
        rules=[TieredGuardrailReservationRequiredLabelRule(message="tiered guardrail reservation needs this field"), TieredGuardrailReservationQuantityRangeRule(min=80, max=1000), TieredGuardrailReservationLabelLengthRule(max_length=120), TieredGuardrailReservationUnitLengthRule(max_length=1000), TieredGuardrailReservationWatermarkRangeRule(min=16, max=1000), TieredGuardrailReservationRateRangeRule(min=5.3, max=2958.1)],
    )


class TieredGuardrailReservationStore(Protocol):
    """Keeps tiered guardrail reservations by code."""

    def find(self, code: str) -> TieredGuardrailReservation | None: ...

    def save(self, item: TieredGuardrailReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGuardrailReservation]: ...


@dataclass
class MemoryTieredGuardrailReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGuardrailReservation]
    order: list[str]

    def find(self, code: str) -> TieredGuardrailReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGuardrailReservation) -> None:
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

    def list(self) -> list[TieredGuardrailReservation]:
        out: list[TieredGuardrailReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_guardrail_reservation_store() -> TieredGuardrailReservationStore:
    return MemoryTieredGuardrailReservationStore(items={}, order=[])


@dataclass
class CachedTieredGuardrailReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGuardrailReservationStore
    entries: dict[str, TieredGuardrailReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGuardrailReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGuardrailReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGuardrailReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGuardrailReservation]:
        return self.inner.list()


def new_cached_tiered_guardrail_reservation_store(
    inner: MemoryTieredGuardrailReservationStore,
    ttl: int,
    clock: Clock,
) -> TieredGuardrailReservationStore:
    return CachedTieredGuardrailReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGuardrailReservationQuery:
    """Selects tiered guardrail reservations. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGuardrailReservation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGuardrailReservation]) -> list[TieredGuardrailReservation]:
        matched: list[TieredGuardrailReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_guardrail_reservations(
    store: TieredGuardrailReservationStore,
    query: TieredGuardrailReservationQuery,
) -> list[TieredGuardrailReservation]:
    return query.apply(store.list())


class TieredGuardrailReservationModifier(Protocol):
    """One step of the tiered guardrail reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredGuardrailReservation, value: float) -> float: ...


@dataclass
class TieredTieredGuardrailReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredGuardrailReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTieredGuardrailReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredGuardrailReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredGuardrailReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredGuardrailReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGuardrailReservationQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: TieredGuardrailReservation, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class UnitTieredGuardrailReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TieredGuardrailReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGuardrailReservationEngine:
    """Runs the tiered guardrail reservation steps in order and keeps a trace of each."""

    steps: list[TieredGuardrailReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredGuardrailReservation) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[TieredGuardrailReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_guardrail_reservation_engine(flags: Registry) -> TieredGuardrailReservationEngine:
    return TieredGuardrailReservationEngine(
        steps=[TieredTieredGuardrailReservationAdjuster(bounds=[2425.0, 5417.0, 5542.0, 6913.0], rates=[0.85, 0.83, 0.83, 1.08]), FlaggedTieredGuardrailReservationAdjuster(flags=flags, flag="tiered-guardrail-reservation-primary", percent=-8.2), MinimumTieredGuardrailReservationAdjuster(minimum=33.9), TieredGuardrailReservationQuantityOffsetAdjuster(weight=1.19), UnitTieredGuardrailReservationAdjuster(factors={"north": 1.0, "south": 1.17})],
        trace=[],
        floor=1.3,
        ceiling=77397.7,
    )


@dataclass
class TieredGuardrailReservationView:
    """How screens and exports show a tiered guardrail reservation."""

    code_text: str
    label: str
    ceiling_text: str
    unit: str
    rate_text: str
    watermark: str
    quantity_text: str
    null_ratio: str
    status_label: str


def to_tiered_guardrail_reservation_view(item: TieredGuardrailReservation) -> TieredGuardrailReservationView:
    return TieredGuardrailReservationView(
        code_text=item.code,
        label=truncate(item.label, 64),
        ceiling_text=format(item.ceiling, ".2f"),
        unit=item.unit,
        rate_text=format(item.rate, ".2f"),
        watermark=str(item.watermark),
        quantity_text=str(item.quantity),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_guardrail_reservation_views(
    items: list[TieredGuardrailReservation],
) -> list[TieredGuardrailReservationView]:
    views: list[TieredGuardrailReservationView] = []
    for item in items:
        views.append(to_tiered_guardrail_reservation_view(item))
    return views


def sum_tiered_guardrail_reservation_view(view: TieredGuardrailReservationView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_rate = float(view.rate_text)
    parsed_watermark = int(view.watermark)
    return parsed_ceiling + parsed_rate + float(parsed_watermark)


@dataclass
class TieredGuardrailReservationWorkflow:
    """Moves tiered guardrail reservations through their life cycle and keeps a journal of what it did."""

    store: TieredGuardrailReservationStore
    validator: TieredGuardrailReservationValidator
    clock: Clock
    journal: list[str]
    engine: TieredGuardrailReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredGuardrailReservationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredGuardrailReservationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail reservation {code} not found")
        result = self.engine.run(item)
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


def new_tiered_guardrail_reservation_workflow(
    store: TieredGuardrailReservationStore,
    clock: Clock,
    flags: Registry,
) -> TieredGuardrailReservationWorkflow:
    return TieredGuardrailReservationWorkflow(
        store=store,
        validator=default_tiered_guardrail_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_guardrail_reservation_engine(flags),
    )


def tiered_guardrail_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_tiered_guardrail_reservation_code(code: str) -> str:
    """Puts a tiered guardrail reservation code in its canonical TGR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TGR-"):
        return clean
    return f"TGR-{clean.replace(' ', '-')}"


def merge_tiered_guardrail_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
