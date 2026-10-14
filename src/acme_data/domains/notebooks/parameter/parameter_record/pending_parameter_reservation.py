"""Pending parameter reservations: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.agreement.regional_parameter_plan import RegionalParameterPlan
from acme_data.domains.notebooks.parameter.agreement.rolling_parameter_agreement import (
    rolling_parameter_agreement_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingParameterReservationStatus(StrEnum):
    """Where a pending parameter reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingParameterReservation:
    """The record of a pending parameter reservation and its current status."""

    code: str
    title: str
    weight: float
    grace_days: int
    phone: str
    owner_team: str
    source: str
    timezone: str
    status: PendingParameterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingParameterReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingParameterReservationStatus) -> bool:
        match self.status:
            case PendingParameterReservationStatus.REQUESTED:
                return next_ == PendingParameterReservationStatus.REVOKED or next_ == PendingParameterReservationStatus.EXPIRED
            case PendingParameterReservationStatus.GRANTED:
                match next_:
                    case PendingParameterReservationStatus.REVOKED | PendingParameterReservationStatus.EXPIRED:
                        return True
                return False
            case PendingParameterReservationStatus.REVOKED:
                match next_:
                    case PendingParameterReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingParameterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending parameter reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(self.weight * float(self.grace_days), 2)

    def copy(self) -> PendingParameterReservation:
        return PendingParameterReservation(
            code=self.code,
            title=self.title,
            weight=self.weight,
            grace_days=self.grace_days,
            phone=self.phone,
            owner_team=self.owner_team,
            source=self.source,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_parameter_reservation(code: str, title: str) -> PendingParameterReservation:
    """Starts a pending parameter reservation in status requested."""
    return PendingParameterReservation(
        code=code,
        title=title,
        weight=0.0,
        grace_days=0,
        phone="",
        owner_team="",
        source="",
        timezone="",
        status=PendingParameterReservationStatus.REQUESTED,
    )


class PendingParameterReservationRule(Protocol):
    """A rule a pending parameter reservation must pass. Check returns its problems, or none."""

    def check(self, item: PendingParameterReservation) -> list[str]: ...


@dataclass
class PendingParameterReservationPhoneLengthRule:
    max_length: int

    def check(self, item: PendingParameterReservation) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingParameterReservationRequiredCodeRule:
    message: str

    def check(self, item: PendingParameterReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingParameterReservationOwnerTeamLengthRule:
    max_length: int

    def check(self, item: PendingParameterReservation) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingParameterReservationWeightRangeRule:
    min: float
    max: float

    def check(self, item: PendingParameterReservation) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class PendingParameterReservationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingParameterReservation) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingParameterReservationCodeLengthRule:
    max_length: int

    def check(self, item: PendingParameterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingParameterReservationValidator:
    """Runs every rule of a pending parameter reservation."""

    rules: list[PendingParameterReservationRule]

    def validate(self, item: PendingParameterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingParameterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingParameterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_parameter_reservation_validator() -> PendingParameterReservationValidator:
    return PendingParameterReservationValidator(
        rules=[PendingParameterReservationPhoneLengthRule(max_length=1000), PendingParameterReservationRequiredCodeRule(message="pending parameter reservation needs this field"), PendingParameterReservationOwnerTeamLengthRule(max_length=3600), PendingParameterReservationWeightRangeRule(min=3.9, max=4344.6), PendingParameterReservationGraceDaysRangeRule(min=32, max=1000), PendingParameterReservationCodeLengthRule(max_length=255)],
    )


class PendingParameterReservationStore(Protocol):
    """Keeps pending parameter reservations by code."""

    def find(self, code: str) -> PendingParameterReservation | None: ...

    def save(self, item: PendingParameterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingParameterReservation]: ...


@dataclass
class MemoryPendingParameterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingParameterReservation]
    order: list[str]

    def find(self, code: str) -> PendingParameterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingParameterReservation) -> None:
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

    def list(self) -> list[PendingParameterReservation]:
        out: list[PendingParameterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_parameter_reservation_store() -> PendingParameterReservationStore:
    return MemoryPendingParameterReservationStore(items={}, order=[])


@dataclass
class CachedPendingParameterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingParameterReservationStore
    entries: dict[str, PendingParameterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingParameterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingParameterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingParameterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingParameterReservation]:
        return self.inner.list()


def new_cached_pending_parameter_reservation_store(
    inner: MemoryPendingParameterReservationStore,
    ttl: int,
    clock: Clock,
) -> PendingParameterReservationStore:
    return CachedPendingParameterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingParameterReservationQuery:
    """Selects pending parameter reservations. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingParameterReservation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingParameterReservation]) -> list[PendingParameterReservation]:
        matched: list[PendingParameterReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_parameter_reservations(
    store: PendingParameterReservationStore,
    query: PendingParameterReservationQuery,
) -> list[PendingParameterReservation]:
    return query.apply(store.list())


@dataclass
class PendingParameterReservationView:
    """How screens and exports show a pending parameter reservation."""

    code_text: str
    title: str
    weight: str
    grace_days: str
    phone: str
    owner_team: str
    source: str
    timezone: str
    status_label: str


def to_pending_parameter_reservation_view(item: PendingParameterReservation) -> PendingParameterReservationView:
    return PendingParameterReservationView(
        code_text=item.code,
        title=item.title,
        weight=format(item.weight, ".2f"),
        grace_days=str(item.grace_days),
        phone=item.phone,
        owner_team=item.owner_team,
        source=item.source,
        timezone=truncate(item.timezone, 120),
        status_label=f"{item.status}".upper(),
    )


def to_pending_parameter_reservation_views(
    items: list[PendingParameterReservation],
) -> list[PendingParameterReservationView]:
    views: list[PendingParameterReservationView] = []
    for item in items:
        views.append(to_pending_parameter_reservation_view(item))
    return views


def sum_pending_parameter_reservation_view(view: PendingParameterReservationView) -> float:
    parsed_weight = float(view.weight)
    parsed_grace_days = int(view.grace_days)
    return parsed_weight + float(parsed_grace_days)


@dataclass
class PendingParameterReservationDesk:
    """Moves pending parameter reservations through their life cycle and keeps a journal of what it did."""

    store: PendingParameterReservationStore
    validator: PendingParameterReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending parameter reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingParameterReservationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending parameter reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingParameterReservationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_pending_parameter_reservation_desk(
    store: PendingParameterReservationStore,
    clock: Clock,
) -> PendingParameterReservationDesk:
    return PendingParameterReservationDesk(
        store=store,
        validator=default_pending_parameter_reservation_validator(),
        clock=clock,
        journal=[],
    )


def pending_parameter_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_pending_parameter_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-parameter-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_parameter_reservation(score: float) -> str:
    """Names the band a pending parameter reservation score falls in."""
    if score < 5.4:
        return "high"
    if score < 73.6:
        return "watch"
    return "minimal"


def summarize_regional_parameter_plans_for_reservation(items: list[RegionalParameterPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_pending_parameter_reservations_from_plan(
    items: list[RegionalParameterPlan],
) -> list[PendingParameterReservation]:
    out: list[PendingParameterReservation] = []
    for item in items:
        derived = new_pending_parameter_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_pending_parameter_reservation(item: PendingParameterReservation) -> float:
    return rolling_parameter_agreement_weight(6, True)
