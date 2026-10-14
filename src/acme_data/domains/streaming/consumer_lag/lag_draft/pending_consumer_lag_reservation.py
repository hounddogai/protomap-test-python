"""Pending consumer lag reservations: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingConsumerLagReservationStatus(StrEnum):
    """Where a pending consumer lag reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingConsumerLagReservation:
    """One pending consumer lag reservation, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    tags: list[str]
    contact_email: str
    sample_rate: float
    floor_value: float
    visible: bool
    retries: int
    checksum: str
    status: PendingConsumerLagReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsumerLagReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingConsumerLagReservationStatus) -> bool:
        match self.status:
            case PendingConsumerLagReservationStatus.DRAFT:
                return next_ == PendingConsumerLagReservationStatus.ACTIVE or next_ == PendingConsumerLagReservationStatus.CLOSED
            case PendingConsumerLagReservationStatus.PENDING:
                return next_ == PendingConsumerLagReservationStatus.ACTIVE or next_ == PendingConsumerLagReservationStatus.CLOSED
            case PendingConsumerLagReservationStatus.ACTIVE:
                return next_ == PendingConsumerLagReservationStatus.SUSPENDED or next_ == PendingConsumerLagReservationStatus.CLOSED
            case PendingConsumerLagReservationStatus.SUSPENDED:
                return next_ == PendingConsumerLagReservationStatus.CLOSED
        return False

    def move_to(self, next_: PendingConsumerLagReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consumer lag reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.ends_at) - float(self.retries), 2)

    def copy(self) -> PendingConsumerLagReservation:
        return PendingConsumerLagReservation(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            tags=self.tags,
            contact_email=self.contact_email,
            sample_rate=self.sample_rate,
            floor_value=self.floor_value,
            visible=self.visible,
            retries=self.retries,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_consumer_lag_reservation(code: str, title: str) -> PendingConsumerLagReservation:
    """Starts a pending consumer lag reservation in status draft."""
    return PendingConsumerLagReservation(
        code=code,
        title=title,
        ends_at=0,
        tags=[],
        contact_email="",
        sample_rate=0.0,
        floor_value=0.0,
        visible=False,
        retries=0,
        checksum="",
        status=PendingConsumerLagReservationStatus.DRAFT,
    )


class PendingConsumerLagReservationRule(Protocol):
    """A rule a pending consumer lag reservation must pass. Check returns its problems, or none."""

    def check(self, item: PendingConsumerLagReservation) -> list[str]: ...


@dataclass
class PendingConsumerLagReservationCodePrefixRule:
    prefix: str

    def check(self, item: PendingConsumerLagReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingConsumerLagReservationContactEmailLengthRule:
    max_length: int

    def check(self, item: PendingConsumerLagReservation) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConsumerLagReservationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingConsumerLagReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class PendingConsumerLagReservationTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PendingConsumerLagReservation) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PendingConsumerLagReservationValidator:
    """Runs every rule of a pending consumer lag reservation."""

    rules: list[PendingConsumerLagReservationRule]

    def validate(self, item: PendingConsumerLagReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingConsumerLagReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConsumerLagReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_consumer_lag_reservation_validator() -> PendingConsumerLagReservationValidator:
    return PendingConsumerLagReservationValidator(
        rules=[PendingConsumerLagReservationCodePrefixRule(prefix="OPS"), PendingConsumerLagReservationContactEmailLengthRule(max_length=86400), PendingConsumerLagReservationAllowedTitleRule(allowed=["adaptive", "batched", "adaptive"]), PendingConsumerLagReservationTagsLimitRule(max_count=255, banned=["weighted", "rolling", "global"])],
    )


class PendingConsumerLagReservationStore(Protocol):
    """Keeps pending consumer lag reservations by code."""

    def find(self, code: str) -> PendingConsumerLagReservation | None: ...

    def save(self, item: PendingConsumerLagReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsumerLagReservation]: ...


@dataclass
class MemoryPendingConsumerLagReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsumerLagReservation]
    order: list[str]

    def find(self, code: str) -> PendingConsumerLagReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsumerLagReservation) -> None:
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

    def list(self) -> list[PendingConsumerLagReservation]:
        out: list[PendingConsumerLagReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consumer_lag_reservation_store() -> PendingConsumerLagReservationStore:
    return MemoryPendingConsumerLagReservationStore(items={}, order=[])


@dataclass
class CachedPendingConsumerLagReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsumerLagReservationStore
    entries: dict[str, PendingConsumerLagReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsumerLagReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsumerLagReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsumerLagReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsumerLagReservation]:
        return self.inner.list()


def new_cached_pending_consumer_lag_reservation_store(
    inner: MemoryPendingConsumerLagReservationStore,
    ttl: int,
    clock: Clock,
) -> PendingConsumerLagReservationStore:
    return CachedPendingConsumerLagReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsumerLagReservationQuery:
    """Selects pending consumer lag reservations. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsumerLagReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsumerLagReservation]) -> list[PendingConsumerLagReservation]:
        matched: list[PendingConsumerLagReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consumer_lag_reservations(
    store: PendingConsumerLagReservationStore,
    query: PendingConsumerLagReservationQuery,
) -> list[PendingConsumerLagReservation]:
    return query.apply(store.list())


class PendingConsumerLagReservationModifier(Protocol):
    """One step of the pending consumer lag reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingConsumerLagReservation, value: float) -> float: ...


@dataclass
class TitlePendingConsumerLagReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingConsumerLagReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingConsumerLagReservationSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: PendingConsumerLagReservation, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredPendingConsumerLagReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingConsumerLagReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingConsumerLagReservationEngine:
    """Runs the pending consumer lag reservation steps in order and keeps a trace of each."""

    steps: list[PendingConsumerLagReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingConsumerLagReservation) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingConsumerLagReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_consumer_lag_reservation_engine() -> PendingConsumerLagReservationEngine:
    return PendingConsumerLagReservationEngine(
        steps=[TitlePendingConsumerLagReservationAdjuster(factors={"retail": 1.02, "north": 1.15, "south": 1.28}), PendingConsumerLagReservationSampleRateOffsetAdjuster(weight=1.61), TieredPendingConsumerLagReservationAdjuster(bounds=[551.0, 923.0, 7063.0], rates=[0.94, 1.04, 0.92])],
        trace=[],
        floor=4.2,
        ceiling=64662.0,
    )


@dataclass
class PendingConsumerLagReservationWorkflow:
    """Moves pending consumer lag reservations through their life cycle and keeps a journal of what it did."""

    store: PendingConsumerLagReservationStore
    validator: PendingConsumerLagReservationValidator
    clock: Clock
    journal: list[str]
    engine: PendingConsumerLagReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending consumer lag reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingConsumerLagReservationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending consumer lag reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingConsumerLagReservationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending consumer lag reservation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_consumer_lag_reservation_workflow(
    store: PendingConsumerLagReservationStore,
    clock: Clock,
) -> PendingConsumerLagReservationWorkflow:
    return PendingConsumerLagReservationWorkflow(
        store=store,
        validator=default_pending_consumer_lag_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_consumer_lag_reservation_engine(),
    )


def probe_pending_consumer_lag_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-consumer-lag-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_consumer_lag_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_pending_consumer_lag_reservation_code(code: str) -> str:
    """Puts a pending consumer lag reservation code in its canonical PCLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCLR-"):
        return clean
    return f"PCLR-{clean.replace(' ', '-')}"
