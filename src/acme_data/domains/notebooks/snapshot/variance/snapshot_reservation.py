"""Snapshot reservations: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.window.legacy_snapshot_proposal import classify_legacy_snapshot_proposal
from acme_data.domains.notebooks.snapshot.window.snapshot_notice import SnapshotNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SnapshotReservationStatus(StrEnum):
    """Where a snapshot reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SnapshotReservation:
    """The record of a snapshot reservation and its current status."""

    code: str
    label: str
    grace_days: int
    discount: float
    source: str
    partition: str
    owner_team: str
    status: SnapshotReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SnapshotReservationStatus) -> bool:
        match self.status:
            case SnapshotReservationStatus.OPEN:
                return next_ == SnapshotReservationStatus.IN_REVIEW
            case SnapshotReservationStatus.IN_REVIEW:
                match next_:
                    case SnapshotReservationStatus.RESOLVED:
                        return True
                return False
            case SnapshotReservationStatus.RESOLVED:
                return next_ == SnapshotReservationStatus.REOPENED
            case SnapshotReservationStatus.REOPENED:
                return next_ == SnapshotReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: SnapshotReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(float(self.grace_days) * self.discount, 2)

    def copy(self) -> SnapshotReservation:
        return SnapshotReservation(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            discount=self.discount,
            source=self.source,
            partition=self.partition,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_snapshot_reservation(code: str, label: str) -> SnapshotReservation:
    """Starts a snapshot reservation in status open."""
    return SnapshotReservation(
        code=code,
        label=label,
        grace_days=0,
        discount=0.0,
        source="",
        partition="",
        owner_team="",
        status=SnapshotReservationStatus.OPEN,
    )


class SnapshotReservationRule(Protocol):
    """A rule a snapshot reservation must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotReservation) -> list[str]: ...


@dataclass
class SnapshotReservationRequiredSourceRule:
    message: str

    def check(self, item: SnapshotReservation) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotReservationCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotReservationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotReservation) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotReservationValidator:
    """Runs every rule of a snapshot reservation."""

    rules: list[SnapshotReservationRule]

    def validate(self, item: SnapshotReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_reservation_validator() -> SnapshotReservationValidator:
    return SnapshotReservationValidator(
        rules=[SnapshotReservationRequiredSourceRule(message="snapshot reservation needs an entry"), SnapshotReservationCodePrefixRule(prefix="ACM"), SnapshotReservationGraceDaysRangeRule(min=16, max=80)],
    )


class SnapshotReservationStore(Protocol):
    """Keeps snapshot reservations by code."""

    def find(self, code: str) -> SnapshotReservation | None: ...

    def save(self, item: SnapshotReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotReservation]: ...


@dataclass
class MemorySnapshotReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotReservation]
    order: list[str]

    def find(self, code: str) -> SnapshotReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotReservation) -> None:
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

    def list(self) -> list[SnapshotReservation]:
        out: list[SnapshotReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_reservation_store() -> SnapshotReservationStore:
    return MemorySnapshotReservationStore(items={}, order=[])


@dataclass
class CachedSnapshotReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotReservationStore
    entries: dict[str, SnapshotReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotReservation]:
        return self.inner.list()


def new_cached_snapshot_reservation_store(
    inner: MemorySnapshotReservationStore,
    ttl: int,
    clock: Clock,
) -> SnapshotReservationStore:
    return CachedSnapshotReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SnapshotReservationQuery:
    """Selects snapshot reservations. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotReservation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotReservation]) -> list[SnapshotReservation]:
        matched: list[SnapshotReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_reservations(
    store: SnapshotReservationStore,
    query: SnapshotReservationQuery,
) -> list[SnapshotReservation]:
    return query.apply(store.list())


def snapshot_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_snapshot_reservation(score: float) -> str:
    """Names the band a snapshot reservation score falls in."""
    if score < 37.8:
        return "minimal"
    if score < 57.4:
        return "elevated"
    if score < 63.6:
        return "critical"
    if score < 67.4:
        return "medium"
    return "ok"


def snapshot_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_snapshot_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_snapshot_notices_for_reservation(items: list[SnapshotNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_snapshot_reservations_from_notice(items: list[SnapshotNotice]) -> list[SnapshotReservation]:
    out: list[SnapshotReservation] = []
    for item in items:
        derived = new_snapshot_reservation(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_snapshot_reservation(item: SnapshotReservation) -> str:
    return classify_legacy_snapshot_proposal(item.net_load())
