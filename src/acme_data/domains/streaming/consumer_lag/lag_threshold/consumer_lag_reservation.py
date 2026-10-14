"""Consumer lag reservations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ConsumerLagReservationStatus(StrEnum):
    """Where a consumer lag reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsumerLagReservation:
    """A consumer lag reservation. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    bytes_scanned: int
    priority: int
    batch_size: int
    status: ConsumerLagReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagReservationStatus) -> bool:
        match self.status:
            case ConsumerLagReservationStatus.CREATED:
                return next_ == ConsumerLagReservationStatus.RETIRED
            case ConsumerLagReservationStatus.VALIDATED:
                match next_:
                    case ConsumerLagReservationStatus.PUBLISHED:
                        return True
                return False
            case ConsumerLagReservationStatus.PUBLISHED:
                match next_:
                    case ConsumerLagReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.priority) + float(self.batch_size), 2)

    def copy(self) -> ConsumerLagReservation:
        return ConsumerLagReservation(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            bytes_scanned=self.bytes_scanned,
            priority=self.priority,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_reservation(code: str, title: str) -> ConsumerLagReservation:
    """Starts a consumer lag reservation in status created."""
    return ConsumerLagReservation(
        code=code,
        title=title,
        pinned=False,
        bytes_scanned=0,
        priority=0,
        batch_size=0,
        status=ConsumerLagReservationStatus.CREATED,
    )


class ConsumerLagReservationRule(Protocol):
    """A rule a consumer lag reservation must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagReservation) -> list[str]: ...


@dataclass
class ConsumerLagReservationCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagReservationRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagReservationCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagReservationTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagReservationValidator:
    """Runs every rule of a consumer lag reservation."""

    rules: list[ConsumerLagReservationRule]

    def validate(self, item: ConsumerLagReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_reservation_validator() -> ConsumerLagReservationValidator:
    return ConsumerLagReservationValidator(
        rules=[ConsumerLagReservationCodeLengthRule(max_length=1000), ConsumerLagReservationRequiredCodeRule(message="consumer lag reservation needs this field"), ConsumerLagReservationCodePrefixRule(prefix="ACM"), ConsumerLagReservationTitleLengthRule(max_length=3600)],
    )


class ConsumerLagReservationStore(Protocol):
    """Keeps consumer lag reservations by code."""

    def find(self, code: str) -> ConsumerLagReservation | None: ...

    def save(self, item: ConsumerLagReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagReservation]: ...


@dataclass
class MemoryConsumerLagReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagReservation]
    order: list[str]

    def find(self, code: str) -> ConsumerLagReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagReservation) -> None:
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

    def list(self) -> list[ConsumerLagReservation]:
        out: list[ConsumerLagReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_reservation_store() -> ConsumerLagReservationStore:
    return MemoryConsumerLagReservationStore(items={}, order=[])


@dataclass
class CachedConsumerLagReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagReservationStore
    entries: dict[str, ConsumerLagReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagReservation]:
        return self.inner.list()


def new_cached_consumer_lag_reservation_store(
    inner: MemoryConsumerLagReservationStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagReservationStore:
    return CachedConsumerLagReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagReservationQuery:
    """Selects consumer lag reservations. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagReservation]) -> list[ConsumerLagReservation]:
        matched: list[ConsumerLagReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_reservations(
    store: ConsumerLagReservationStore,
    query: ConsumerLagReservationQuery,
) -> list[ConsumerLagReservation]:
    return query.apply(store.list())


@dataclass
class ConsumerLagReservationView:
    """How screens and exports show a consumer lag reservation."""

    code: str
    title: str
    pinned: str
    bytes_scanned: str
    priority: str
    batch_size: str
    status_label: str


def to_consumer_lag_reservation_view(item: ConsumerLagReservation) -> ConsumerLagReservationView:
    return ConsumerLagReservationView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 120),
        pinned=f"{item.pinned}",
        bytes_scanned=str(item.bytes_scanned),
        priority=str(item.priority),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_reservation_views(items: list[ConsumerLagReservation]) -> list[ConsumerLagReservationView]:
    views: list[ConsumerLagReservationView] = []
    for item in items:
        views.append(to_consumer_lag_reservation_view(item))
    return views


def sum_consumer_lag_reservation_view(view: ConsumerLagReservationView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_priority = int(view.priority)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_bytes_scanned) + float(parsed_priority) + float(parsed_batch_size)


@dataclass
class ConsumerLagReservationWorkflow:
    """Moves consumer lag reservations through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagReservationStore
    validator: ConsumerLagReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_consumer_lag_reservation_workflow(
    store: ConsumerLagReservationStore,
    clock: Clock,
) -> ConsumerLagReservationWorkflow:
    return ConsumerLagReservationWorkflow(
        store=store,
        validator=default_consumer_lag_reservation_validator(),
        clock=clock,
        journal=[],
    )


def merge_consumer_lag_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_consumer_lag_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
