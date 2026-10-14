"""Incident reservations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentReservationStatus(StrEnum):
    """Where a incident reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IncidentReservation:
    """The record of a incident reservation and its current status."""

    code: str
    label: str
    active: bool
    accuracy: float
    currency: str
    budget: float
    created_at: int
    status: IncidentReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IncidentReservationStatus) -> bool:
        match self.status:
            case IncidentReservationStatus.IDLE:
                return next_ == IncidentReservationStatus.WARMING or next_ == IncidentReservationStatus.READY
            case IncidentReservationStatus.WARMING:
                match next_:
                    case IncidentReservationStatus.STOPPED:
                        return True
                return False
            case IncidentReservationStatus.READY:
                return next_ == IncidentReservationStatus.STOPPED
            case IncidentReservationStatus.DRAINING:
                return next_ == IncidentReservationStatus.STOPPED
        return False

    def move_to(self, next_: IncidentReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'incident reservation'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.budget + float(self.created_at), 2)

    def copy(self) -> IncidentReservation:
        return IncidentReservation(
            code=self.code,
            label=self.label,
            active=self.active,
            accuracy=self.accuracy,
            currency=self.currency,
            budget=self.budget,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_reservation(code: str, label: str) -> IncidentReservation:
    """Starts a incident reservation in status idle."""
    return IncidentReservation(
        code=code,
        label=label,
        active=False,
        accuracy=0.0,
        currency="",
        budget=0.0,
        created_at=0,
        status=IncidentReservationStatus.IDLE,
    )


class IncidentReservationRule(Protocol):
    """A rule a incident reservation must pass. Check returns its problems, or none."""

    def check(self, item: IncidentReservation) -> list[str]: ...


@dataclass
class IncidentReservationRequiredCurrencyRule:
    message: str

    def check(self, item: IncidentReservation) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentReservationAllowedLabelRule:
    allowed: list[str]

    def check(self, item: IncidentReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class IncidentReservationCodeLengthRule:
    max_length: int

    def check(self, item: IncidentReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentReservationActiveGuardRule:
    limit: float

    def check(self, item: IncidentReservation) -> list[str]:
        if item.active and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while active"]
        return []


@dataclass
class IncidentReservationCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: IncidentReservation) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class IncidentReservationValidator:
    """Runs every rule of a incident reservation."""

    rules: list[IncidentReservationRule]

    def validate(self, item: IncidentReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_reservation_validator() -> IncidentReservationValidator:
    return IncidentReservationValidator(
        rules=[IncidentReservationRequiredCurrencyRule(message="incident reservation needs an entry"), IncidentReservationAllowedLabelRule(allowed=[]), IncidentReservationCodeLengthRule(max_length=16), IncidentReservationActiveGuardRule(limit=4.7), IncidentReservationCreatedAtRangeRule(min=80, max=255)],
    )


class IncidentReservationStore(Protocol):
    """Keeps incident reservations by code."""

    def find(self, code: str) -> IncidentReservation | None: ...

    def save(self, item: IncidentReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentReservation]: ...


@dataclass
class MemoryIncidentReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentReservation]
    order: list[str]

    def find(self, code: str) -> IncidentReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentReservation) -> None:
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

    def list(self) -> list[IncidentReservation]:
        out: list[IncidentReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_reservation_store() -> IncidentReservationStore:
    return MemoryIncidentReservationStore(items={}, order=[])


@dataclass
class CachedIncidentReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentReservationStore
    entries: dict[str, IncidentReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentReservation]:
        return self.inner.list()


def new_cached_incident_reservation_store(
    inner: MemoryIncidentReservationStore,
    ttl: int,
    clock: Clock,
) -> IncidentReservationStore:
    return CachedIncidentReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IncidentReservationQuery:
    """Selects incident reservations. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentReservation]) -> list[IncidentReservation]:
        matched: list[IncidentReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_reservations(
    store: IncidentReservationStore,
    query: IncidentReservationQuery,
) -> list[IncidentReservation]:
    return query.apply(store.list())


class IncidentReservationStep(Protocol):
    """One step of the incident reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentReservation, value: float) -> float: ...


@dataclass
class CapIncidentReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedIncidentReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelIncidentReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: IncidentReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentIncidentReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIncidentReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class IncidentReservationEngine:
    """Runs the incident reservation steps in order and keeps a trace of each."""

    steps: list[IncidentReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IncidentReservation) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_incident_reservation_engine(flags: Registry) -> IncidentReservationEngine:
    return IncidentReservationEngine(
        steps=[CapIncidentReservationAdjuster(cap=14498.0), FlaggedIncidentReservationAdjuster(flags=flags, flag="incident-reservation-weighted", percent=-2.4), LabelIncidentReservationAdjuster(factors={"west": 1.33}), PercentIncidentReservationAdjuster(percent=-19.9), RoundingIncidentReservationAdjuster(step=0.25)],
        trace=[],
        floor=0.3,
        ceiling=7099.6,
    )


@dataclass
class IncidentReservationView:
    """How screens and exports show a incident reservation."""

    code: str
    label_text: str
    active: str
    accuracy: str
    currency: str
    budget_text: str
    created_at: str
    status_label: str


def to_incident_reservation_view(item: IncidentReservation) -> IncidentReservationView:
    return IncidentReservationView(
        code=truncate(item.code, 120),
        label_text=item.label,
        active=f"{item.active}",
        accuracy=format(item.accuracy, ".2f"),
        currency=item.currency,
        budget_text=format(item.budget, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_incident_reservation_views(items: list[IncidentReservation]) -> list[IncidentReservationView]:
    views: list[IncidentReservationView] = []
    for item in items:
        views.append(to_incident_reservation_view(item))
    return views


def sum_incident_reservation_view(view: IncidentReservationView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget_text)
    parsed_created_at = int(view.created_at)
    return parsed_accuracy + parsed_budget + float(parsed_created_at)


@dataclass
class IncidentReservationReport:
    """Totals of incident reservations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_incident_reservation_report(
    title: str,
    items: list[IncidentReservation],
    clock: Clock,
) -> IncidentReservationReport:
    groups: dict[str, list[IncidentReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return IncidentReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentReservationCoordinator:
    """Moves incident reservations through their life cycle and keeps a journal of what it did."""

    store: IncidentReservationStore
    validator: IncidentReservationValidator
    clock: Clock
    journal: list[str]
    engine: IncidentReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentReservationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentReservationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident reservation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_incident_reservation_coordinator(
    store: IncidentReservationStore,
    clock: Clock,
    flags: Registry,
) -> IncidentReservationCoordinator:
    return IncidentReservationCoordinator(
        store=store,
        validator=default_incident_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_reservation_engine(flags),
    )


def probe_incident_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def incident_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def incident_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
