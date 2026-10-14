"""Adaptive check run reservations: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.quota.capped_expectation_request import CappedExpectationRequest
from acme_data.domains.quality.expectation.quota.tiered_expectation_audit import (
    normalize_tiered_expectation_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveCheckRunReservationStatus(StrEnum):
    """Where a adaptive check run reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveCheckRunReservation:
    """A adaptive check run reservation. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    model_id: str
    archived: bool
    grace_days: int
    window_days: int
    phone: str
    pinned: bool
    status: AdaptiveCheckRunReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCheckRunReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCheckRunReservationStatus) -> bool:
        match self.status:
            case AdaptiveCheckRunReservationStatus.OPEN:
                match next_:
                    case AdaptiveCheckRunReservationStatus.IN_REVIEW | AdaptiveCheckRunReservationStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveCheckRunReservationStatus.IN_REVIEW:
                match next_:
                    case AdaptiveCheckRunReservationStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveCheckRunReservationStatus.RESOLVED:
                match next_:
                    case AdaptiveCheckRunReservationStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveCheckRunReservationStatus.REOPENED:
                match next_:
                    case AdaptiveCheckRunReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveCheckRunReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive check run reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) * self.score, 2)

    def copy(self) -> AdaptiveCheckRunReservation:
        return AdaptiveCheckRunReservation(
            code=self.code,
            label=self.label,
            score=self.score,
            model_id=self.model_id,
            archived=self.archived,
            grace_days=self.grace_days,
            window_days=self.window_days,
            phone=self.phone,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_check_run_reservation(code: str, label: str) -> AdaptiveCheckRunReservation:
    """Starts a adaptive check run reservation in status open."""
    return AdaptiveCheckRunReservation(
        code=code,
        label=label,
        score=0.0,
        model_id="",
        archived=False,
        grace_days=0,
        window_days=0,
        phone="",
        pinned=False,
        status=AdaptiveCheckRunReservationStatus.OPEN,
    )


class AdaptiveCheckRunReservationRule(Protocol):
    """A rule a adaptive check run reservation must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCheckRunReservation) -> list[str]: ...


@dataclass
class AdaptiveCheckRunReservationRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveCheckRunReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCheckRunReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveCheckRunReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class AdaptiveCheckRunReservationPhoneLengthRule:
    max_length: int

    def check(self, item: AdaptiveCheckRunReservation) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCheckRunReservationValidator:
    """Runs every rule of a adaptive check run reservation."""

    rules: list[AdaptiveCheckRunReservationRule]

    def validate(self, item: AdaptiveCheckRunReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveCheckRunReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCheckRunReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_check_run_reservation_validator() -> AdaptiveCheckRunReservationValidator:
    return AdaptiveCheckRunReservationValidator(
        rules=[AdaptiveCheckRunReservationRequiredLabelRule(message="adaptive check run reservation needs this field"), AdaptiveCheckRunReservationAllowedCodeRule(allowed=["primary"]), AdaptiveCheckRunReservationPhoneLengthRule(max_length=120)],
    )


class AdaptiveCheckRunReservationStore(Protocol):
    """Keeps adaptive check run reservations by code."""

    def find(self, code: str) -> AdaptiveCheckRunReservation | None: ...

    def save(self, item: AdaptiveCheckRunReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCheckRunReservation]: ...


@dataclass
class MemoryAdaptiveCheckRunReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCheckRunReservation]
    order: list[str]

    def find(self, code: str) -> AdaptiveCheckRunReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCheckRunReservation) -> None:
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

    def list(self) -> list[AdaptiveCheckRunReservation]:
        out: list[AdaptiveCheckRunReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_check_run_reservation_store() -> AdaptiveCheckRunReservationStore:
    return MemoryAdaptiveCheckRunReservationStore(items={}, order=[])


@dataclass
class CachedAdaptiveCheckRunReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCheckRunReservationStore
    entries: dict[str, AdaptiveCheckRunReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCheckRunReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCheckRunReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCheckRunReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCheckRunReservation]:
        return self.inner.list()


def new_cached_adaptive_check_run_reservation_store(
    inner: MemoryAdaptiveCheckRunReservationStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCheckRunReservationStore:
    return CachedAdaptiveCheckRunReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCheckRunReservationQuery:
    """Selects adaptive check run reservations. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCheckRunReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCheckRunReservation]) -> list[AdaptiveCheckRunReservation]:
        matched: list[AdaptiveCheckRunReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_check_run_reservations(
    store: AdaptiveCheckRunReservationStore,
    query: AdaptiveCheckRunReservationQuery,
) -> list[AdaptiveCheckRunReservation]:
    return query.apply(store.list())


class AdaptiveCheckRunReservationFactor(Protocol):
    """One step of the adaptive check run reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCheckRunReservation, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveCheckRunReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveCheckRunReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelAdaptiveCheckRunReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveCheckRunReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveCheckRunReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveCheckRunReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveCheckRunReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveCheckRunReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveCheckRunReservationEngine:
    """Runs the adaptive check run reservation steps in order and keeps a trace of each."""

    steps: list[AdaptiveCheckRunReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveCheckRunReservation) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCheckRunReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_check_run_reservation_engine(flags: Registry) -> AdaptiveCheckRunReservationEngine:
    return AdaptiveCheckRunReservationEngine(
        steps=[FlaggedAdaptiveCheckRunReservationAdjuster(flags=flags, flag="adaptive-check-run-reservation-scheduled", percent=-0.8), LabelAdaptiveCheckRunReservationAdjuster(factors={"north": 0.84}), PercentAdaptiveCheckRunReservationAdjuster(percent=21.6), MinimumAdaptiveCheckRunReservationAdjuster(minimum=42.6)],
        trace=[],
        floor=3.3,
        ceiling=21458.7,
    )


@dataclass
class AdaptiveCheckRunReservationReport:
    """Totals of adaptive check run reservations by label."""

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


def build_adaptive_check_run_reservation_report(
    title: str,
    items: list[AdaptiveCheckRunReservation],
    clock: Clock,
) -> AdaptiveCheckRunReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveCheckRunReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveCheckRunReservationManager:
    """Moves adaptive check run reservations through their life cycle and keeps a journal of what it did."""

    store: AdaptiveCheckRunReservationStore
    validator: AdaptiveCheckRunReservationValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveCheckRunReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive check run reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveCheckRunReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive check run reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveCheckRunReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive check run reservation {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_check_run_reservation_manager(
    store: AdaptiveCheckRunReservationStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveCheckRunReservationManager:
    return AdaptiveCheckRunReservationManager(
        store=store,
        validator=default_adaptive_check_run_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_check_run_reservation_engine(flags),
    )


def adaptive_check_run_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62525.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62525.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_check_run_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_capped_expectation_requests_for_reservation(
    items: list[CappedExpectationRequest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_adaptive_check_run_reservations_from_request(
    items: list[CappedExpectationRequest],
) -> list[AdaptiveCheckRunReservation]:
    out: list[AdaptiveCheckRunReservation] = []
    for item in items:
        derived = new_adaptive_check_run_reservation(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_adaptive_check_run_reservation(item: AdaptiveCheckRunReservation) -> str:
    return normalize_tiered_expectation_audit_code(item.code)
