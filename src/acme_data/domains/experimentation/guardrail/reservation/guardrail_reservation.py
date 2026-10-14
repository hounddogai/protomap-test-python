"""Guardrail reservations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailReservationStatus(StrEnum):
    """Where a guardrail reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GuardrailReservation:
    """The record of a guardrail reservation and its current status."""

    code: str
    label: str
    reviewer: str
    column: str
    external_ref: str
    amount: float
    segment: str
    checksum: str
    minimum: float
    status: GuardrailReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GuardrailReservationStatus) -> bool:
        match self.status:
            case GuardrailReservationStatus.REQUESTED:
                return next_ == GuardrailReservationStatus.EXPIRED
            case GuardrailReservationStatus.GRANTED:
                return next_ == GuardrailReservationStatus.REVOKED or next_ == GuardrailReservationStatus.EXPIRED
            case GuardrailReservationStatus.REVOKED:
                return next_ == GuardrailReservationStatus.EXPIRED
        return False

    def move_to(self, next_: GuardrailReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'guardrail reservation'} {self.code}"

    def net_volume(self) -> float:
        return round(self.minimum * self.amount, 2)

    def copy(self) -> GuardrailReservation:
        return GuardrailReservation(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            column=self.column,
            external_ref=self.external_ref,
            amount=self.amount,
            segment=self.segment,
            checksum=self.checksum,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_guardrail_reservation(code: str, label: str) -> GuardrailReservation:
    """Starts a guardrail reservation in status requested."""
    return GuardrailReservation(
        code=code,
        label=label,
        reviewer="",
        column="",
        external_ref="",
        amount=0.0,
        segment="",
        checksum="",
        minimum=0.0,
        status=GuardrailReservationStatus.REQUESTED,
    )


class GuardrailReservationRule(Protocol):
    """A rule a guardrail reservation must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailReservation) -> list[str]: ...


@dataclass
class GuardrailReservationRequiredLabelRule:
    message: str

    def check(self, item: GuardrailReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailReservationAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: GuardrailReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is blocked"]
        return []


@dataclass
class GuardrailReservationRequiredReviewerRule:
    message: str

    def check(self, item: GuardrailReservation) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailReservationAmountRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailReservation) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailReservationRequiredCodeRule:
    message: str

    def check(self, item: GuardrailReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailReservationMinimumRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailReservation) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class GuardrailReservationValidator:
    """Runs every rule of a guardrail reservation."""

    rules: list[GuardrailReservationRule]

    def validate(self, item: GuardrailReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_reservation_validator() -> GuardrailReservationValidator:
    return GuardrailReservationValidator(
        rules=[GuardrailReservationRequiredLabelRule(message="guardrail reservation needs this field"), GuardrailReservationAllowedExternalRefRule(allowed=[]), GuardrailReservationRequiredReviewerRule(message="guardrail reservation needs an entry"), GuardrailReservationAmountRangeRule(min=7.2, max=1307.5), GuardrailReservationRequiredCodeRule(message="guardrail reservation needs this field"), GuardrailReservationMinimumRangeRule(min=1.9, max=4783.9)],
    )


class GuardrailReservationStore(Protocol):
    """Keeps guardrail reservations by code."""

    def find(self, code: str) -> GuardrailReservation | None: ...

    def save(self, item: GuardrailReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailReservation]: ...


@dataclass
class MemoryGuardrailReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailReservation]
    order: list[str]

    def find(self, code: str) -> GuardrailReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailReservation) -> None:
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

    def list(self) -> list[GuardrailReservation]:
        out: list[GuardrailReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_reservation_store() -> GuardrailReservationStore:
    return MemoryGuardrailReservationStore(items={}, order=[])


@dataclass
class CachedGuardrailReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailReservationStore
    entries: dict[str, GuardrailReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailReservation]:
        return self.inner.list()


def new_cached_guardrail_reservation_store(
    inner: MemoryGuardrailReservationStore,
    ttl: int,
    clock: Clock,
) -> GuardrailReservationStore:
    return CachedGuardrailReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GuardrailReservationQuery:
    """Selects guardrail reservations. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailReservation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailReservation]) -> list[GuardrailReservation]:
        matched: list[GuardrailReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_reservations(
    store: GuardrailReservationStore,
    query: GuardrailReservationQuery,
) -> list[GuardrailReservation]:
    return query.apply(store.list())


class GuardrailReservationFactor(Protocol):
    """One step of the guardrail reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailReservation, value: float) -> float: ...


@dataclass
class PercentGuardrailReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailReservationMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: GuardrailReservation, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class SegmentGuardrailReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: GuardrailReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGuardrailReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailReservationEngine:
    """Runs the guardrail reservation steps in order and keeps a trace of each."""

    steps: list[GuardrailReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GuardrailReservation) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[GuardrailReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_guardrail_reservation_engine(flags: Registry) -> GuardrailReservationEngine:
    return GuardrailReservationEngine(
        steps=[PercentGuardrailReservationAdjuster(percent=7.8), GuardrailReservationMinimumOffsetAdjuster(weight=1.14), SegmentGuardrailReservationAdjuster(factors={"west": 1.23, "south": 0.85}), FlaggedGuardrailReservationAdjuster(flags=flags, flag="guardrail-reservation-batched", percent=7.5)],
        trace=[],
        floor=3.7,
        ceiling=5278.2,
    )


@dataclass
class GuardrailReservationView:
    """How screens and exports show a guardrail reservation."""

    code_text: str
    label: str
    reviewer: str
    column: str
    external_ref: str
    amount: str
    segment_text: str
    checksum_text: str
    minimum: str
    status_label: str


def to_guardrail_reservation_view(item: GuardrailReservation) -> GuardrailReservationView:
    return GuardrailReservationView(
        code_text=item.code,
        label=item.label,
        reviewer=item.reviewer,
        column=item.column,
        external_ref=truncate(item.external_ref, 120),
        amount=format(item.amount, ".2f"),
        segment_text=truncate(item.segment, 40),
        checksum_text=item.checksum,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_reservation_views(items: list[GuardrailReservation]) -> list[GuardrailReservationView]:
    views: list[GuardrailReservationView] = []
    for item in items:
        views.append(to_guardrail_reservation_view(item))
    return views


def sum_guardrail_reservation_view(view: GuardrailReservationView) -> float:
    parsed_amount = float(view.amount)
    parsed_minimum = float(view.minimum)
    return parsed_amount + parsed_minimum


@dataclass
class GuardrailReservationReport:
    """Totals of guardrail reservations by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_guardrail_reservation_report(
    title: str,
    items: list[GuardrailReservation],
    clock: Clock,
) -> GuardrailReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailReservationWorkflow:
    """Moves guardrail reservations through their life cycle and keeps a journal of what it did."""

    store: GuardrailReservationStore
    validator: GuardrailReservationValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail reservation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_guardrail_reservation_workflow(
    store: GuardrailReservationStore,
    clock: Clock,
    flags: Registry,
) -> GuardrailReservationWorkflow:
    return GuardrailReservationWorkflow(
        store=store,
        validator=default_guardrail_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_reservation_engine(flags),
    )


def normalize_guardrail_reservation_code(code: str) -> str:
    """Puts a guardrail reservation code in its canonical GR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GR-"):
        return clean
    return f"GR-{clean.replace(' ', '-')}"


def classify_guardrail_reservation(score: float) -> str:
    """Names the band a guardrail reservation score falls in."""
    if score < 64.5:
        return "ok"
    if score < 76.9:
        return "watch"
    return "medium"


def guardrail_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99215.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99215.0:
            break
        spent += amount
        accepted += 1
    return accepted
