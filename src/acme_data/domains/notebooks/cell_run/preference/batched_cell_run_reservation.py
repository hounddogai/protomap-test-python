"""Batched cell run reservations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BatchedCellRunReservationStatus(StrEnum):
    """Where a batched cell run reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedCellRunReservation:
    """The record of a batched cell run reservation and its current status."""

    code: str
    title: str
    limit: int
    amount: float
    maximum: float
    schema_version: int
    archived: bool
    score: float
    dataset_id: str
    channel: str
    floor_value: float
    status: BatchedCellRunReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCellRunReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedCellRunReservationStatus) -> bool:
        match self.status:
            case BatchedCellRunReservationStatus.NEW:
                return next_ == BatchedCellRunReservationStatus.RUNNING or next_ == BatchedCellRunReservationStatus.DONE
            case BatchedCellRunReservationStatus.QUEUED:
                match next_:
                    case BatchedCellRunReservationStatus.DONE | BatchedCellRunReservationStatus.FAILED:
                        return True
                return False
            case BatchedCellRunReservationStatus.RUNNING:
                return next_ == BatchedCellRunReservationStatus.DONE or next_ == BatchedCellRunReservationStatus.FAILED
            case BatchedCellRunReservationStatus.DONE:
                return next_ == BatchedCellRunReservationStatus.FAILED
        return False

    def move_to(self, next_: BatchedCellRunReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cell run reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(self.amount + float(self.limit), 2)

    def copy(self) -> BatchedCellRunReservation:
        return BatchedCellRunReservation(
            code=self.code,
            title=self.title,
            limit=self.limit,
            amount=self.amount,
            maximum=self.maximum,
            schema_version=self.schema_version,
            archived=self.archived,
            score=self.score,
            dataset_id=self.dataset_id,
            channel=self.channel,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_cell_run_reservation(code: str, title: str) -> BatchedCellRunReservation:
    """Starts a batched cell run reservation in status new."""
    return BatchedCellRunReservation(
        code=code,
        title=title,
        limit=0,
        amount=0.0,
        maximum=0.0,
        schema_version=0,
        archived=False,
        score=0.0,
        dataset_id="",
        channel="",
        floor_value=0.0,
        status=BatchedCellRunReservationStatus.NEW,
    )


class BatchedCellRunReservationRule(Protocol):
    """A rule a batched cell run reservation must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCellRunReservation) -> list[str]: ...


@dataclass
class BatchedCellRunReservationRequiredTitleRule:
    message: str

    def check(self, item: BatchedCellRunReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunReservationSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedCellRunReservation) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class BatchedCellRunReservationLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedCellRunReservation) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class BatchedCellRunReservationRequiredDatasetIdRule:
    message: str

    def check(self, item: BatchedCellRunReservation) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunReservationRequiredChannelRule:
    message: str

    def check(self, item: BatchedCellRunReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunReservationValidator:
    """Runs every rule of a batched cell run reservation."""

    rules: list[BatchedCellRunReservationRule]

    def validate(self, item: BatchedCellRunReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedCellRunReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCellRunReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cell_run_reservation_validator() -> BatchedCellRunReservationValidator:
    return BatchedCellRunReservationValidator(
        rules=[BatchedCellRunReservationRequiredTitleRule(message="batched cell run reservation needs a value"), BatchedCellRunReservationSchemaVersionRangeRule(min=255, max=86400), BatchedCellRunReservationLimitRangeRule(min=64, max=120), BatchedCellRunReservationRequiredDatasetIdRule(message="batched cell run reservation needs a value"), BatchedCellRunReservationRequiredChannelRule(message="batched cell run reservation needs a value")],
    )


class BatchedCellRunReservationStore(Protocol):
    """Keeps batched cell run reservations by code."""

    def find(self, code: str) -> BatchedCellRunReservation | None: ...

    def save(self, item: BatchedCellRunReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCellRunReservation]: ...


@dataclass
class MemoryBatchedCellRunReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCellRunReservation]
    order: list[str]

    def find(self, code: str) -> BatchedCellRunReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCellRunReservation) -> None:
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

    def list(self) -> list[BatchedCellRunReservation]:
        out: list[BatchedCellRunReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_cell_run_reservation_store() -> BatchedCellRunReservationStore:
    return MemoryBatchedCellRunReservationStore(items={}, order=[])


@dataclass
class CachedBatchedCellRunReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCellRunReservationStore
    entries: dict[str, BatchedCellRunReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCellRunReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCellRunReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCellRunReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCellRunReservation]:
        return self.inner.list()


def new_cached_batched_cell_run_reservation_store(
    inner: MemoryBatchedCellRunReservationStore,
    ttl: int,
    clock: Clock,
) -> BatchedCellRunReservationStore:
    return CachedBatchedCellRunReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCellRunReservationQuery:
    """Selects batched cell run reservations. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCellRunReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCellRunReservation]) -> list[BatchedCellRunReservation]:
        matched: list[BatchedCellRunReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_cell_run_reservations(
    store: BatchedCellRunReservationStore,
    query: BatchedCellRunReservationQuery,
) -> list[BatchedCellRunReservation]:
    return query.apply(store.list())


@dataclass
class BatchedCellRunReservationView:
    """How screens and exports show a batched cell run reservation."""

    code: str
    title: str
    limit: str
    amount: str
    maximum: str
    schema_version_text: str
    archived: str
    score: str
    dataset_id_text: str
    channel: str
    floor_value: str
    status_label: str


def to_batched_cell_run_reservation_view(item: BatchedCellRunReservation) -> BatchedCellRunReservationView:
    return BatchedCellRunReservationView(
        code=truncate(item.code, 80),
        title=item.title,
        limit=str(item.limit),
        amount=format(item.amount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        schema_version_text=str(item.schema_version),
        archived=f"{item.archived}",
        score=format(item.score, ".2f"),
        dataset_id_text=truncate(item.dataset_id, 120),
        channel=item.channel,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_cell_run_reservation_views(
    items: list[BatchedCellRunReservation],
) -> list[BatchedCellRunReservationView]:
    views: list[BatchedCellRunReservationView] = []
    for item in items:
        views.append(to_batched_cell_run_reservation_view(item))
    return views


def sum_batched_cell_run_reservation_view(view: BatchedCellRunReservationView) -> float:
    parsed_limit = int(view.limit)
    parsed_amount = float(view.amount)
    parsed_maximum = float(view.maximum)
    return float(parsed_limit) + parsed_amount + parsed_maximum


@dataclass
class BatchedCellRunReservationDesk:
    """Moves batched cell run reservations through their life cycle and keeps a journal of what it did."""

    store: BatchedCellRunReservationStore
    validator: BatchedCellRunReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCellRunReservationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCellRunReservationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_batched_cell_run_reservation_desk(
    store: BatchedCellRunReservationStore,
    clock: Clock,
) -> BatchedCellRunReservationDesk:
    return BatchedCellRunReservationDesk(
        store=store,
        validator=default_batched_cell_run_reservation_validator(),
        clock=clock,
        journal=[],
    )


def batched_cell_run_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_batched_cell_run_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_batched_cell_run_reservation(score: float) -> str:
    """Names the band a batched cell run reservation score falls in."""
    if score < 12.7:
        return "critical"
    if score < 51.8:
        return "high"
    if score < 96.4:
        return "medium"
    if score < 97.7:
        return "ok"
    return "watch"


def batched_cell_run_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
