"""Parameter reservations: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.rule.cell_run_rule import CellRunRule, cell_run_rule_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ParameterReservationStatus(StrEnum):
    """Where a parameter reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterReservation:
    """A parameter reservation as the parameter team keeps it."""

    code: str
    name: str
    priority: int
    sequence: int
    dataset_id: str
    status: ParameterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterReservationStatus) -> bool:
        match self.status:
            case ParameterReservationStatus.REQUESTED:
                return next_ == ParameterReservationStatus.GRANTED
            case ParameterReservationStatus.GRANTED:
                return next_ == ParameterReservationStatus.REVOKED or next_ == ParameterReservationStatus.EXPIRED
            case ParameterReservationStatus.REVOKED:
                match next_:
                    case ParameterReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.priority) + float(self.sequence), 2)

    def copy(self) -> ParameterReservation:
        return ParameterReservation(
            code=self.code,
            name=self.name,
            priority=self.priority,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_reservation(code: str, name: str) -> ParameterReservation:
    """Starts a parameter reservation in status requested."""
    return ParameterReservation(
        code=code,
        name=name,
        priority=0,
        sequence=0,
        dataset_id="",
        status=ParameterReservationStatus.REQUESTED,
    )


class ParameterReservationRule(Protocol):
    """A rule a parameter reservation must pass. Check returns its problems, or none."""

    def check(self, item: ParameterReservation) -> list[str]: ...


@dataclass
class ParameterReservationRequiredCodeRule:
    message: str

    def check(self, item: ParameterReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterReservationRequiredNameRule:
    message: str

    def check(self, item: ParameterReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterReservationCodeLengthRule:
    max_length: int

    def check(self, item: ParameterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterReservationRequiredDatasetIdRule:
    message: str

    def check(self, item: ParameterReservation) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterReservationValidator:
    """Runs every rule of a parameter reservation."""

    rules: list[ParameterReservationRule]

    def validate(self, item: ParameterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_reservation_validator() -> ParameterReservationValidator:
    return ParameterReservationValidator(
        rules=[ParameterReservationRequiredCodeRule(message="parameter reservation needs a value"), ParameterReservationRequiredNameRule(message="parameter reservation needs this field"), ParameterReservationCodeLengthRule(max_length=86400), ParameterReservationRequiredDatasetIdRule(message="parameter reservation needs a value")],
    )


class ParameterReservationStore(Protocol):
    """Keeps parameter reservations by code."""

    def find(self, code: str) -> ParameterReservation | None: ...

    def save(self, item: ParameterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterReservation]: ...


@dataclass
class MemoryParameterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterReservation]
    order: list[str]

    def find(self, code: str) -> ParameterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterReservation) -> None:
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

    def list(self) -> list[ParameterReservation]:
        out: list[ParameterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_reservation_store() -> ParameterReservationStore:
    return MemoryParameterReservationStore(items={}, order=[])


@dataclass
class CachedParameterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterReservationStore
    entries: dict[str, ParameterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterReservation]:
        return self.inner.list()


def new_cached_parameter_reservation_store(
    inner: MemoryParameterReservationStore,
    ttl: int,
    clock: Clock,
) -> ParameterReservationStore:
    return CachedParameterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ParameterReservationQuery:
    """Selects parameter reservations. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterReservation]) -> list[ParameterReservation]:
        matched: list[ParameterReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_reservations(
    store: ParameterReservationStore,
    query: ParameterReservationQuery,
) -> list[ParameterReservation]:
    return query.apply(store.list())


class ParameterReservationStep(Protocol):
    """One step of the parameter reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterReservation, value: float) -> float: ...


@dataclass
class NameParameterReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ParameterReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ParameterReservationPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ParameterReservation, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedParameterReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapParameterReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ParameterReservationEngine:
    """Runs the parameter reservation steps in order and keeps a trace of each."""

    steps: list[ParameterReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterReservation) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ParameterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_reservation_engine(flags: Registry) -> ParameterReservationEngine:
    return ParameterReservationEngine(
        steps=[NameParameterReservationAdjuster(factors={"retail": 1.09}), ParameterReservationPriorityOffsetAdjuster(weight=1.99), FlaggedParameterReservationAdjuster(flags=flags, flag="parameter-reservation-legacy", percent=-1.9), CapParameterReservationAdjuster(cap=37600.0)],
        trace=[],
        floor=4.0,
        ceiling=81880.7,
    )


@dataclass
class ParameterReservationWorkflow:
    """Moves parameter reservations through their life cycle and keeps a journal of what it did."""

    store: ParameterReservationStore
    validator: ParameterReservationValidator
    clock: Clock
    journal: list[str]
    engine: ParameterReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter reservation {code} not found")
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


def new_parameter_reservation_workflow(
    store: ParameterReservationStore,
    clock: Clock,
    flags: Registry,
) -> ParameterReservationWorkflow:
    return ParameterReservationWorkflow(
        store=store,
        validator=default_parameter_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_reservation_engine(flags),
    )


def probe_parameter_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def parameter_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cell_run_rules_for_reservation(items: list[CellRunRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_parameter_reservations_from_rule(items: list[CellRunRule]) -> list[ParameterReservation]:
    out: list[ParameterReservation] = []
    for item in items:
        derived = new_parameter_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_parameter_reservation(item: ParameterReservation) -> str:
    return cell_run_rule_bucket(item.weighted_value())
