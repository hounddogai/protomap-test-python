"""Idle cluster checkpoints: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class IdleClusterCheckpointStatus(StrEnum):
    """Where a idle cluster checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IdleClusterCheckpoint:
    """One idle cluster checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    null_ratio: float
    source: str
    currency: str
    owner_id: str
    reviewer: str
    duration_minutes: int
    status: IdleClusterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterCheckpointStatus) -> bool:
        match self.status:
            case IdleClusterCheckpointStatus.CREATED:
                match next_:
                    case IdleClusterCheckpointStatus.PUBLISHED:
                        return True
                return False
            case IdleClusterCheckpointStatus.VALIDATED:
                return next_ == IdleClusterCheckpointStatus.PUBLISHED or next_ == IdleClusterCheckpointStatus.RETIRED
            case IdleClusterCheckpointStatus.PUBLISHED:
                match next_:
                    case IdleClusterCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'idle cluster checkpoint'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) + self.null_ratio, 2)

    def copy(self) -> IdleClusterCheckpoint:
        return IdleClusterCheckpoint(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            source=self.source,
            currency=self.currency,
            owner_id=self.owner_id,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_idle_cluster_checkpoint(code: str, title: str) -> IdleClusterCheckpoint:
    """Starts a idle cluster checkpoint in status created."""
    return IdleClusterCheckpoint(
        code=code,
        title=title,
        null_ratio=0.0,
        source="",
        currency="",
        owner_id="",
        reviewer="",
        duration_minutes=0,
        status=IdleClusterCheckpointStatus.CREATED,
    )


class IdleClusterCheckpointRule(Protocol):
    """A rule a idle cluster checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterCheckpoint) -> list[str]: ...


@dataclass
class IdleClusterCheckpointRequiredCurrencyRule:
    message: str

    def check(self, item: IdleClusterCheckpoint) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterCheckpointAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: IdleClusterCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is blocked"]
        return []


@dataclass
class IdleClusterCheckpointCurrencyLengthRule:
    max_length: int

    def check(self, item: IdleClusterCheckpoint) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterCheckpointRequiredTitleRule:
    message: str

    def check(self, item: IdleClusterCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterCheckpointSourceLengthRule:
    max_length: int

    def check(self, item: IdleClusterCheckpoint) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterCheckpointValidator:
    """Runs every rule of a idle cluster checkpoint."""

    rules: list[IdleClusterCheckpointRule]

    def validate(self, item: IdleClusterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_checkpoint_validator() -> IdleClusterCheckpointValidator:
    return IdleClusterCheckpointValidator(
        rules=[IdleClusterCheckpointRequiredCurrencyRule(message="idle cluster checkpoint needs an entry"), IdleClusterCheckpointAllowedCurrencyRule(allowed=["capped", "batched", "strict"]), IdleClusterCheckpointCurrencyLengthRule(max_length=64), IdleClusterCheckpointCodeLengthRule(max_length=32), IdleClusterCheckpointRequiredTitleRule(message="idle cluster checkpoint needs a value"), IdleClusterCheckpointSourceLengthRule(max_length=120)],
    )


class IdleClusterCheckpointStore(Protocol):
    """Keeps idle cluster checkpoints by code."""

    def find(self, code: str) -> IdleClusterCheckpoint | None: ...

    def save(self, item: IdleClusterCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterCheckpoint]: ...


@dataclass
class MemoryIdleClusterCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterCheckpoint]
    order: list[str]

    def find(self, code: str) -> IdleClusterCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterCheckpoint) -> None:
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

    def list(self) -> list[IdleClusterCheckpoint]:
        out: list[IdleClusterCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_checkpoint_store() -> IdleClusterCheckpointStore:
    return MemoryIdleClusterCheckpointStore(items={}, order=[])


@dataclass
class CachedIdleClusterCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterCheckpointStore
    entries: dict[str, IdleClusterCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterCheckpoint]:
        return self.inner.list()


def new_cached_idle_cluster_checkpoint_store(
    inner: MemoryIdleClusterCheckpointStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterCheckpointStore:
    return CachedIdleClusterCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterCheckpointQuery:
    """Selects idle cluster checkpoints. Empty fields match all."""

    source: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterCheckpoint) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterCheckpoint]) -> list[IdleClusterCheckpoint]:
        matched: list[IdleClusterCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_checkpoints(
    store: IdleClusterCheckpointStore,
    query: IdleClusterCheckpointQuery,
) -> list[IdleClusterCheckpoint]:
    return query.apply(store.list())


@dataclass
class IdleClusterCheckpointView:
    """How screens and exports show a idle cluster checkpoint."""

    code_text: str
    title: str
    null_ratio: str
    source: str
    currency: str
    owner_id: str
    reviewer: str
    duration_minutes: str
    status_label: str


def to_idle_cluster_checkpoint_view(item: IdleClusterCheckpoint) -> IdleClusterCheckpointView:
    return IdleClusterCheckpointView(
        code_text=truncate(item.code, 40),
        title=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        source=item.source,
        currency=item.currency,
        owner_id=item.owner_id,
        reviewer=item.reviewer,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_checkpoint_views(items: list[IdleClusterCheckpoint]) -> list[IdleClusterCheckpointView]:
    views: list[IdleClusterCheckpointView] = []
    for item in items:
        views.append(to_idle_cluster_checkpoint_view(item))
    return views


def sum_idle_cluster_checkpoint_view(view: IdleClusterCheckpointView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_null_ratio + float(parsed_duration_minutes)


@dataclass
class IdleClusterCheckpointCoordinator:
    """Moves idle cluster checkpoints through their life cycle and keeps a journal of what it did."""

    store: IdleClusterCheckpointStore
    validator: IdleClusterCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterCheckpointStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterCheckpointStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_idle_cluster_checkpoint_coordinator(
    store: IdleClusterCheckpointStore,
    clock: Clock,
) -> IdleClusterCheckpointCoordinator:
    return IdleClusterCheckpointCoordinator(
        store=store,
        validator=default_idle_cluster_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def normalize_idle_cluster_checkpoint_code(code: str) -> str:
    """Puts a idle cluster checkpoint code in its canonical ICC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICC-"):
        return clean
    return f"ICC-{clean.replace(' ', '-')}"


def idle_cluster_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
