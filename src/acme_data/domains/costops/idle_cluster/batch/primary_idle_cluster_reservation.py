"""Primary idle cluster reservations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryIdleClusterReservationStatus(StrEnum):
    """Where a primary idle cluster reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryIdleClusterReservation:
    """A primary idle cluster reservation as the idle cluster team keeps it."""

    code: str
    name: str
    channel: str
    retries: int
    accuracy: float
    created_at: int
    ceiling: float
    batch_size: int
    status: PrimaryIdleClusterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIdleClusterReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIdleClusterReservationStatus) -> bool:
        match self.status:
            case PrimaryIdleClusterReservationStatus.NEW:
                match next_:
                    case PrimaryIdleClusterReservationStatus.QUEUED:
                        return True
                return False
            case PrimaryIdleClusterReservationStatus.QUEUED:
                match next_:
                    case PrimaryIdleClusterReservationStatus.DONE | PrimaryIdleClusterReservationStatus.FAILED:
                        return True
                return False
            case PrimaryIdleClusterReservationStatus.RUNNING:
                return next_ == PrimaryIdleClusterReservationStatus.DONE or next_ == PrimaryIdleClusterReservationStatus.FAILED
            case PrimaryIdleClusterReservationStatus.DONE:
                match next_:
                    case PrimaryIdleClusterReservationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryIdleClusterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary idle cluster reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'primary idle cluster reservation'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.retries) + float(self.batch_size), 2)

    def copy(self) -> PrimaryIdleClusterReservation:
        return PrimaryIdleClusterReservation(
            code=self.code,
            name=self.name,
            channel=self.channel,
            retries=self.retries,
            accuracy=self.accuracy,
            created_at=self.created_at,
            ceiling=self.ceiling,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_idle_cluster_reservation(code: str, name: str) -> PrimaryIdleClusterReservation:
    """Starts a primary idle cluster reservation in status new."""
    return PrimaryIdleClusterReservation(
        code=code,
        name=name,
        channel="",
        retries=0,
        accuracy=0.0,
        created_at=0,
        ceiling=0.0,
        batch_size=0,
        status=PrimaryIdleClusterReservationStatus.NEW,
    )


class PrimaryIdleClusterReservationRule(Protocol):
    """A rule a primary idle cluster reservation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIdleClusterReservation) -> list[str]: ...


@dataclass
class PrimaryIdleClusterReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryIdleClusterReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class PrimaryIdleClusterReservationCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryIdleClusterReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryIdleClusterReservationRequiredChannelRule:
    message: str

    def check(self, item: PrimaryIdleClusterReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryIdleClusterReservationRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryIdleClusterReservation) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class PrimaryIdleClusterReservationCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryIdleClusterReservation) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryIdleClusterReservationCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryIdleClusterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIdleClusterReservationValidator:
    """Runs every rule of a primary idle cluster reservation."""

    rules: list[PrimaryIdleClusterReservationRule]

    def validate(self, item: PrimaryIdleClusterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryIdleClusterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIdleClusterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_idle_cluster_reservation_validator() -> PrimaryIdleClusterReservationValidator:
    return PrimaryIdleClusterReservationValidator(
        rules=[PrimaryIdleClusterReservationAllowedCodeRule(allowed=["adaptive", "seasonal", "tiered"]), PrimaryIdleClusterReservationCodePrefixRule(prefix="Q"), PrimaryIdleClusterReservationRequiredChannelRule(message="primary idle cluster reservation needs an entry"), PrimaryIdleClusterReservationRetriesRangeRule(min=80, max=255), PrimaryIdleClusterReservationCreatedAtRangeRule(min=32, max=80), PrimaryIdleClusterReservationCodeLengthRule(max_length=16)],
    )


class PrimaryIdleClusterReservationStore(Protocol):
    """Keeps primary idle cluster reservations by code."""

    def find(self, code: str) -> PrimaryIdleClusterReservation | None: ...

    def save(self, item: PrimaryIdleClusterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryIdleClusterReservation]: ...


@dataclass
class MemoryPrimaryIdleClusterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryIdleClusterReservation]
    order: list[str]

    def find(self, code: str) -> PrimaryIdleClusterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryIdleClusterReservation) -> None:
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

    def list(self) -> list[PrimaryIdleClusterReservation]:
        out: list[PrimaryIdleClusterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_idle_cluster_reservation_store() -> PrimaryIdleClusterReservationStore:
    return MemoryPrimaryIdleClusterReservationStore(items={}, order=[])


@dataclass
class CachedPrimaryIdleClusterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryIdleClusterReservationStore
    entries: dict[str, PrimaryIdleClusterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryIdleClusterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryIdleClusterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryIdleClusterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryIdleClusterReservation]:
        return self.inner.list()


def new_cached_primary_idle_cluster_reservation_store(
    inner: MemoryPrimaryIdleClusterReservationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryIdleClusterReservationStore:
    return CachedPrimaryIdleClusterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryIdleClusterReservationQuery:
    """Selects primary idle cluster reservations. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryIdleClusterReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryIdleClusterReservation]) -> list[PrimaryIdleClusterReservation]:
        matched: list[PrimaryIdleClusterReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_idle_cluster_reservations(
    store: PrimaryIdleClusterReservationStore,
    query: PrimaryIdleClusterReservationQuery,
) -> list[PrimaryIdleClusterReservation]:
    return query.apply(store.list())


@dataclass
class PrimaryIdleClusterReservationView:
    """How screens and exports show a primary idle cluster reservation."""

    code: str
    name: str
    channel_text: str
    retries: str
    accuracy: str
    created_at: str
    ceiling_text: str
    batch_size: str
    status_label: str


def to_primary_idle_cluster_reservation_view(
    item: PrimaryIdleClusterReservation,
) -> PrimaryIdleClusterReservationView:
    return PrimaryIdleClusterReservationView(
        code=item.code,
        name=item.name,
        channel_text=item.channel,
        retries=str(item.retries),
        accuracy=format(item.accuracy, ".2f"),
        created_at=str(item.created_at),
        ceiling_text=format(item.ceiling, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_primary_idle_cluster_reservation_views(
    items: list[PrimaryIdleClusterReservation],
) -> list[PrimaryIdleClusterReservationView]:
    views: list[PrimaryIdleClusterReservationView] = []
    for item in items:
        views.append(to_primary_idle_cluster_reservation_view(item))
    return views


def sum_primary_idle_cluster_reservation_view(view: PrimaryIdleClusterReservationView) -> float:
    parsed_retries = int(view.retries)
    parsed_accuracy = float(view.accuracy)
    parsed_created_at = int(view.created_at)
    return float(parsed_retries) + parsed_accuracy + float(parsed_created_at)


@dataclass
class PrimaryIdleClusterReservationService:
    """Moves primary idle cluster reservations through their life cycle and keeps a journal of what it did."""

    store: PrimaryIdleClusterReservationStore
    validator: PrimaryIdleClusterReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryIdleClusterReservationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryIdleClusterReservationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_primary_idle_cluster_reservation_service(
    store: PrimaryIdleClusterReservationStore,
    clock: Clock,
) -> PrimaryIdleClusterReservationService:
    return PrimaryIdleClusterReservationService(
        store=store,
        validator=default_primary_idle_cluster_reservation_validator(),
        clock=clock,
        journal=[],
    )


def probe_primary_idle_cluster_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-idle-cluster-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_idle_cluster_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_idle_cluster_reservation(score: float) -> str:
    """Names the band a primary idle cluster reservation score falls in."""
    if score < 9.5:
        return "watch"
    if score < 32.0:
        return "medium"
    if score < 88.2:
        return "high"
    return "minimal"


def normalize_primary_idle_cluster_reservation_code(code: str) -> str:
    """Puts a primary idle cluster reservation code in its canonical PICR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PICR-"):
        return clean
    return f"PICR-{clean.replace(' ', '-')}"
