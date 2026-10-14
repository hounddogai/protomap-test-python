"""Consumer lag checkpoints: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ConsumerLagCheckpointStatus(StrEnum):
    """Where a consumer lag checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConsumerLagCheckpoint:
    """A consumer lag checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    attempts: int
    job_id: str
    summary: str
    status: ConsumerLagCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagCheckpointStatus) -> bool:
        match self.status:
            case ConsumerLagCheckpointStatus.REQUESTED:
                match next_:
                    case ConsumerLagCheckpointStatus.REVOKED:
                        return True
                return False
            case ConsumerLagCheckpointStatus.GRANTED:
                return next_ == ConsumerLagCheckpointStatus.REVOKED
            case ConsumerLagCheckpointStatus.REVOKED:
                return next_ == ConsumerLagCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: ConsumerLagCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> ConsumerLagCheckpoint:
        return ConsumerLagCheckpoint(
            code=self.code,
            name=self.name,
            active=self.active,
            attempts=self.attempts,
            job_id=self.job_id,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consumer_lag_checkpoint(code: str, name: str) -> ConsumerLagCheckpoint:
    """Starts a consumer lag checkpoint in status requested."""
    return ConsumerLagCheckpoint(
        code=code,
        name=name,
        active=False,
        attempts=0,
        job_id="",
        summary="",
        status=ConsumerLagCheckpointStatus.REQUESTED,
    )


class ConsumerLagCheckpointRule(Protocol):
    """A rule a consumer lag checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagCheckpoint) -> list[str]: ...


@dataclass
class ConsumerLagCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ConsumerLagCheckpointRequiredJobIdRule:
    message: str

    def check(self, item: ConsumerLagCheckpoint) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagCheckpointNameLengthRule:
    max_length: int

    def check(self, item: ConsumerLagCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagCheckpointValidator:
    """Runs every rule of a consumer lag checkpoint."""

    rules: list[ConsumerLagCheckpointRule]

    def validate(self, item: ConsumerLagCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_checkpoint_validator() -> ConsumerLagCheckpointValidator:
    return ConsumerLagCheckpointValidator(
        rules=[ConsumerLagCheckpointAllowedCodeRule(allowed=["strict", "capped"]), ConsumerLagCheckpointRequiredJobIdRule(message="consumer lag checkpoint needs a value"), ConsumerLagCheckpointNameLengthRule(max_length=120), ConsumerLagCheckpointCodeLengthRule(max_length=255)],
    )


class ConsumerLagCheckpointStore(Protocol):
    """Keeps consumer lag checkpoints by code."""

    def find(self, code: str) -> ConsumerLagCheckpoint | None: ...

    def save(self, item: ConsumerLagCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagCheckpoint]: ...


@dataclass
class MemoryConsumerLagCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagCheckpoint]
    order: list[str]

    def find(self, code: str) -> ConsumerLagCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagCheckpoint) -> None:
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

    def list(self) -> list[ConsumerLagCheckpoint]:
        out: list[ConsumerLagCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_checkpoint_store() -> ConsumerLagCheckpointStore:
    return MemoryConsumerLagCheckpointStore(items={}, order=[])


@dataclass
class CachedConsumerLagCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagCheckpointStore
    entries: dict[str, ConsumerLagCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagCheckpoint]:
        return self.inner.list()


def new_cached_consumer_lag_checkpoint_store(
    inner: MemoryConsumerLagCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagCheckpointStore:
    return CachedConsumerLagCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagCheckpointQuery:
    """Selects consumer lag checkpoints. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagCheckpoint]) -> list[ConsumerLagCheckpoint]:
        matched: list[ConsumerLagCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_checkpoints(
    store: ConsumerLagCheckpointStore,
    query: ConsumerLagCheckpointQuery,
) -> list[ConsumerLagCheckpoint]:
    return query.apply(store.list())


@dataclass
class ConsumerLagCheckpointView:
    """How screens and exports show a consumer lag checkpoint."""

    code_text: str
    name: str
    active: str
    attempts: str
    job_id: str
    summary_text: str
    status_label: str


def to_consumer_lag_checkpoint_view(item: ConsumerLagCheckpoint) -> ConsumerLagCheckpointView:
    return ConsumerLagCheckpointView(
        code_text=item.code,
        name=item.name,
        active=f"{item.active}",
        attempts=str(item.attempts),
        job_id=truncate(item.job_id, 64),
        summary_text=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_checkpoint_views(items: list[ConsumerLagCheckpoint]) -> list[ConsumerLagCheckpointView]:
    views: list[ConsumerLagCheckpointView] = []
    for item in items:
        views.append(to_consumer_lag_checkpoint_view(item))
    return views


def sum_consumer_lag_checkpoint_view(view: ConsumerLagCheckpointView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


@dataclass
class ConsumerLagCheckpointService:
    """Moves consumer lag checkpoints through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagCheckpointStore
    validator: ConsumerLagCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagCheckpointStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagCheckpointStatus.EXPIRED)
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


def new_consumer_lag_checkpoint_service(
    store: ConsumerLagCheckpointStore,
    clock: Clock,
) -> ConsumerLagCheckpointService:
    return ConsumerLagCheckpointService(
        store=store,
        validator=default_consumer_lag_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def merge_consumer_lag_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_consumer_lag_checkpoint_code(code: str) -> str:
    """Puts a consumer lag checkpoint code in its canonical CLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLC-"):
        return clean
    return f"CLC-{clean.replace(' ', '-')}"


def classify_consumer_lag_checkpoint(score: float) -> str:
    """Names the band a consumer lag checkpoint score falls in."""
    if score < 47.8:
        return "minimal"
    if score < 69.8:
        return "high"
    if score < 88.6:
        return "elevated"
    return "ok"
