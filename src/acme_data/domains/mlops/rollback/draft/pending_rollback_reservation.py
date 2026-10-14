"""Pending rollback reservations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingRollbackReservationStatus(StrEnum):
    """Where a pending rollback reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingRollbackReservation:
    """The record of a pending rollback reservation and its current status."""

    code: str
    title: str
    approved: bool
    maximum: float
    segment: str
    expires_at: int
    retries: int
    status: PendingRollbackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRollbackReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingRollbackReservationStatus) -> bool:
        match self.status:
            case PendingRollbackReservationStatus.REQUESTED:
                return next_ == PendingRollbackReservationStatus.GRANTED
            case PendingRollbackReservationStatus.GRANTED:
                return next_ == PendingRollbackReservationStatus.REVOKED or next_ == PendingRollbackReservationStatus.EXPIRED
            case PendingRollbackReservationStatus.REVOKED:
                match next_:
                    case PendingRollbackReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingRollbackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending rollback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'pending rollback reservation'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.expires_at) * float(self.retries), 2)

    def copy(self) -> PendingRollbackReservation:
        return PendingRollbackReservation(
            code=self.code,
            title=self.title,
            approved=self.approved,
            maximum=self.maximum,
            segment=self.segment,
            expires_at=self.expires_at,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_rollback_reservation(code: str, title: str) -> PendingRollbackReservation:
    """Starts a pending rollback reservation in status requested."""
    return PendingRollbackReservation(
        code=code,
        title=title,
        approved=False,
        maximum=0.0,
        segment="",
        expires_at=0,
        retries=0,
        status=PendingRollbackReservationStatus.REQUESTED,
    )


class PendingRollbackReservationRule(Protocol):
    """A rule a pending rollback reservation must pass. Check returns its problems, or none."""

    def check(self, item: PendingRollbackReservation) -> list[str]: ...


@dataclass
class PendingRollbackReservationTitleLengthRule:
    max_length: int

    def check(self, item: PendingRollbackReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRollbackReservationCodeLengthRule:
    max_length: int

    def check(self, item: PendingRollbackReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRollbackReservationApprovedGuardRule:
    limit: float

    def check(self, item: PendingRollbackReservation) -> list[str]:
        if item.approved and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while approved"]
        return []


@dataclass
class PendingRollbackReservationMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PendingRollbackReservation) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingRollbackReservationValidator:
    """Runs every rule of a pending rollback reservation."""

    rules: list[PendingRollbackReservationRule]

    def validate(self, item: PendingRollbackReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingRollbackReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRollbackReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_rollback_reservation_validator() -> PendingRollbackReservationValidator:
    return PendingRollbackReservationValidator(
        rules=[PendingRollbackReservationTitleLengthRule(max_length=120), PendingRollbackReservationCodeLengthRule(max_length=1000), PendingRollbackReservationApprovedGuardRule(limit=1.3), PendingRollbackReservationMaximumRangeRule(min=3.3, max=2917.4)],
    )


class PendingRollbackReservationStore(Protocol):
    """Keeps pending rollback reservations by code."""

    def find(self, code: str) -> PendingRollbackReservation | None: ...

    def save(self, item: PendingRollbackReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingRollbackReservation]: ...


@dataclass
class MemoryPendingRollbackReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingRollbackReservation]
    order: list[str]

    def find(self, code: str) -> PendingRollbackReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingRollbackReservation) -> None:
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

    def list(self) -> list[PendingRollbackReservation]:
        out: list[PendingRollbackReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_rollback_reservation_store() -> PendingRollbackReservationStore:
    return MemoryPendingRollbackReservationStore(items={}, order=[])


@dataclass
class CachedPendingRollbackReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingRollbackReservationStore
    entries: dict[str, PendingRollbackReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingRollbackReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingRollbackReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingRollbackReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingRollbackReservation]:
        return self.inner.list()


def new_cached_pending_rollback_reservation_store(
    inner: MemoryPendingRollbackReservationStore,
    ttl: int,
    clock: Clock,
) -> PendingRollbackReservationStore:
    return CachedPendingRollbackReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingRollbackReservationQuery:
    """Selects pending rollback reservations. Empty fields match all."""

    segment: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingRollbackReservation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingRollbackReservation]) -> list[PendingRollbackReservation]:
        matched: list[PendingRollbackReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_rollback_reservations(
    store: PendingRollbackReservationStore,
    query: PendingRollbackReservationQuery,
) -> list[PendingRollbackReservation]:
    return query.apply(store.list())


class PendingRollbackReservationFactor(Protocol):
    """One step of the pending rollback reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingRollbackReservation, value: float) -> float: ...


@dataclass
class TieredPendingRollbackReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingRollbackReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingRollbackReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingRollbackReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPendingRollbackReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingRollbackReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingRollbackReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingRollbackReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingRollbackReservationExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: PendingRollbackReservation, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapPendingRollbackReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingRollbackReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingRollbackReservationEngine:
    """Runs the pending rollback reservation steps in order and keeps a trace of each."""

    steps: list[PendingRollbackReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingRollbackReservation) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[PendingRollbackReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_rollback_reservation_engine(flags: Registry) -> PendingRollbackReservationEngine:
    return PendingRollbackReservationEngine(
        steps=[TieredPendingRollbackReservationAdjuster(bounds=[1581.0, 2882.0, 7536.0], rates=[1.04, 0.88, 0.96]), MinimumPendingRollbackReservationAdjuster(minimum=44.0), RoundingPendingRollbackReservationAdjuster(step=0.25), FlaggedPendingRollbackReservationAdjuster(flags=flags, flag="pending-rollback-reservation-weighted", percent=4.3), PendingRollbackReservationExpiresAtOffsetAdjuster(weight=1.22), CapPendingRollbackReservationAdjuster(cap=28983.0)],
        trace=[],
        floor=2.3,
        ceiling=79561.9,
    )


@dataclass
class PendingRollbackReservationView:
    """How screens and exports show a pending rollback reservation."""

    code_text: str
    title_text: str
    approved: str
    maximum: str
    segment_text: str
    expires_at_text: str
    retries: str
    status_label: str


def to_pending_rollback_reservation_view(item: PendingRollbackReservation) -> PendingRollbackReservationView:
    return PendingRollbackReservationView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        approved=f"{item.approved}",
        maximum=format(item.maximum, ".2f"),
        segment_text=item.segment,
        expires_at_text=str(item.expires_at),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_pending_rollback_reservation_views(
    items: list[PendingRollbackReservation],
) -> list[PendingRollbackReservationView]:
    views: list[PendingRollbackReservationView] = []
    for item in items:
        views.append(to_pending_rollback_reservation_view(item))
    return views


def sum_pending_rollback_reservation_view(view: PendingRollbackReservationView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_expires_at = int(view.expires_at_text)
    parsed_retries = int(view.retries)
    return parsed_maximum + float(parsed_expires_at) + float(parsed_retries)


@dataclass
class PendingRollbackReservationManager:
    """Moves pending rollback reservations through their life cycle and keeps a journal of what it did."""

    store: PendingRollbackReservationStore
    validator: PendingRollbackReservationValidator
    clock: Clock
    journal: list[str]
    engine: PendingRollbackReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingRollbackReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingRollbackReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback reservation {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_rollback_reservation_manager(
    store: PendingRollbackReservationStore,
    clock: Clock,
    flags: Registry,
) -> PendingRollbackReservationManager:
    return PendingRollbackReservationManager(
        store=store,
        validator=default_pending_rollback_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_rollback_reservation_engine(flags),
    )


def pending_rollback_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72123.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72123.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_pending_rollback_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-rollback-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
