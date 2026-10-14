"""Fallback replay reservations: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackReplayReservationStatus(StrEnum):
    """Where a fallback replay reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackReplayReservation:
    """A fallback replay reservation. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    budget: float
    minimum: float
    freshness_hours: int
    status: FallbackReplayReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackReplayReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackReplayReservationStatus) -> bool:
        match self.status:
            case FallbackReplayReservationStatus.CREATED:
                return next_ == FallbackReplayReservationStatus.RETIRED
            case FallbackReplayReservationStatus.VALIDATED:
                match next_:
                    case FallbackReplayReservationStatus.PUBLISHED | FallbackReplayReservationStatus.RETIRED:
                        return True
                return False
            case FallbackReplayReservationStatus.PUBLISHED:
                return next_ == FallbackReplayReservationStatus.RETIRED
        return False

    def move_to(self, next_: FallbackReplayReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback replay reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.freshness_hours) - self.budget, 2)

    def copy(self) -> FallbackReplayReservation:
        return FallbackReplayReservation(
            code=self.code,
            label=self.label,
            rate=self.rate,
            budget=self.budget,
            minimum=self.minimum,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_replay_reservation(code: str, label: str) -> FallbackReplayReservation:
    """Starts a fallback replay reservation in status created."""
    return FallbackReplayReservation(
        code=code,
        label=label,
        rate=0.0,
        budget=0.0,
        minimum=0.0,
        freshness_hours=0,
        status=FallbackReplayReservationStatus.CREATED,
    )


class FallbackReplayReservationRule(Protocol):
    """A rule a fallback replay reservation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackReplayReservation) -> list[str]: ...


@dataclass
class FallbackReplayReservationMinimumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackReplayReservation) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackReplayReservationAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FallbackReplayReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class FallbackReplayReservationBudgetRangeRule:
    min: float
    max: float

    def check(self, item: FallbackReplayReservation) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class FallbackReplayReservationCodePrefixRule:
    prefix: str

    def check(self, item: FallbackReplayReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackReplayReservationValidator:
    """Runs every rule of a fallback replay reservation."""

    rules: list[FallbackReplayReservationRule]

    def validate(self, item: FallbackReplayReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackReplayReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackReplayReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_replay_reservation_validator() -> FallbackReplayReservationValidator:
    return FallbackReplayReservationValidator(
        rules=[FallbackReplayReservationMinimumRangeRule(min=2.4, max=4008.9), FallbackReplayReservationAllowedLabelRule(allowed=[]), FallbackReplayReservationBudgetRangeRule(min=1.1, max=455.1), FallbackReplayReservationCodePrefixRule(prefix="OPS")],
    )


class FallbackReplayReservationStore(Protocol):
    """Keeps fallback replay reservations by code."""

    def find(self, code: str) -> FallbackReplayReservation | None: ...

    def save(self, item: FallbackReplayReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackReplayReservation]: ...


@dataclass
class MemoryFallbackReplayReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackReplayReservation]
    order: list[str]

    def find(self, code: str) -> FallbackReplayReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackReplayReservation) -> None:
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

    def list(self) -> list[FallbackReplayReservation]:
        out: list[FallbackReplayReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_replay_reservation_store() -> FallbackReplayReservationStore:
    return MemoryFallbackReplayReservationStore(items={}, order=[])


@dataclass
class CachedFallbackReplayReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackReplayReservationStore
    entries: dict[str, FallbackReplayReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackReplayReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackReplayReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackReplayReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackReplayReservation]:
        return self.inner.list()


def new_cached_fallback_replay_reservation_store(
    inner: MemoryFallbackReplayReservationStore,
    ttl: int,
    clock: Clock,
) -> FallbackReplayReservationStore:
    return CachedFallbackReplayReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackReplayReservationQuery:
    """Selects fallback replay reservations. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackReplayReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackReplayReservation]) -> list[FallbackReplayReservation]:
        matched: list[FallbackReplayReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_replay_reservations(
    store: FallbackReplayReservationStore,
    query: FallbackReplayReservationQuery,
) -> list[FallbackReplayReservation]:
    return query.apply(store.list())


def probe_fallback_replay_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-replay-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_replay_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_fallback_replay_reservation_code(code: str) -> str:
    """Puts a fallback replay reservation code in its canonical FRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRR-"):
        return clean
    return f"FRR-{clean.replace(' ', '-')}"


def fallback_replay_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
