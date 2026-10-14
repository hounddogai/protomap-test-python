"""Dead letter digests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DeadLetterDigestStatus(StrEnum):
    """Where a dead letter digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DeadLetterDigest:
    """A dead letter digest. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    dataset_id: str
    attributes: dict[str, str]
    watermark: int
    notes: str
    rate: float
    active: bool
    sequence: int
    row_count: int
    status: DeadLetterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterDigestStatus) -> bool:
        match self.status:
            case DeadLetterDigestStatus.OPEN:
                return next_ == DeadLetterDigestStatus.ARCHIVED
            case DeadLetterDigestStatus.IN_REVIEW:
                match next_:
                    case DeadLetterDigestStatus.REOPENED:
                        return True
                return False
            case DeadLetterDigestStatus.RESOLVED:
                match next_:
                    case DeadLetterDigestStatus.REOPENED | DeadLetterDigestStatus.ARCHIVED:
                        return True
                return False
            case DeadLetterDigestStatus.REOPENED:
                match next_:
                    case DeadLetterDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(float(self.watermark) + float(self.starts_at), 2)

    def copy(self) -> DeadLetterDigest:
        return DeadLetterDigest(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            dataset_id=self.dataset_id,
            attributes=self.attributes,
            watermark=self.watermark,
            notes=self.notes,
            rate=self.rate,
            active=self.active,
            sequence=self.sequence,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dead_letter_digest(code: str, label: str) -> DeadLetterDigest:
    """Starts a dead letter digest in status open."""
    return DeadLetterDigest(
        code=code,
        label=label,
        starts_at=0,
        dataset_id="",
        attributes={},
        watermark=0,
        notes="",
        rate=0.0,
        active=False,
        sequence=0,
        row_count=0,
        status=DeadLetterDigestStatus.OPEN,
    )


class DeadLetterDigestRule(Protocol):
    """A rule a dead letter digest must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterDigest) -> list[str]: ...


@dataclass
class DeadLetterDigestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterDigest) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterDigestRateRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterDigest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterDigestCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterDigestDatasetIdLengthRule:
    max_length: int

    def check(self, item: DeadLetterDigest) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterDigestNotesLengthRule:
    max_length: int

    def check(self, item: DeadLetterDigest) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterDigestValidator:
    """Runs every rule of a dead letter digest."""

    rules: list[DeadLetterDigestRule]

    def validate(self, item: DeadLetterDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_digest_validator() -> DeadLetterDigestValidator:
    return DeadLetterDigestValidator(
        rules=[DeadLetterDigestStartsAtRangeRule(min=120, max=1000), DeadLetterDigestRateRangeRule(min=4.5, max=1557.4), DeadLetterDigestCodePrefixRule(prefix="OPS"), DeadLetterDigestDatasetIdLengthRule(max_length=255), DeadLetterDigestNotesLengthRule(max_length=86400)],
    )


class DeadLetterDigestStore(Protocol):
    """Keeps dead letter digests by code."""

    def find(self, code: str) -> DeadLetterDigest | None: ...

    def save(self, item: DeadLetterDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterDigest]: ...


@dataclass
class MemoryDeadLetterDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterDigest]
    order: list[str]

    def find(self, code: str) -> DeadLetterDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterDigest) -> None:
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

    def list(self) -> list[DeadLetterDigest]:
        out: list[DeadLetterDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_digest_store() -> DeadLetterDigestStore:
    return MemoryDeadLetterDigestStore(items={}, order=[])


@dataclass
class CachedDeadLetterDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterDigestStore
    entries: dict[str, DeadLetterDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterDigest]:
        return self.inner.list()


def new_cached_dead_letter_digest_store(
    inner: MemoryDeadLetterDigestStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterDigestStore:
    return CachedDeadLetterDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterDigestQuery:
    """Selects dead letter digests. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterDigest]) -> list[DeadLetterDigest]:
        matched: list[DeadLetterDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_digests(store: DeadLetterDigestStore, query: DeadLetterDigestQuery) -> list[DeadLetterDigest]:
    return query.apply(store.list())


@dataclass
class DeadLetterDigestView:
    """How screens and exports show a dead letter digest."""

    code_text: str
    label: str
    starts_at_text: str
    dataset_id: str
    watermark: str
    notes: str
    rate: str
    active_text: str
    sequence: str
    row_count: str
    status_label: str


def to_dead_letter_digest_view(item: DeadLetterDigest) -> DeadLetterDigestView:
    return DeadLetterDigestView(
        code_text=truncate(item.code, 64),
        label=item.label,
        starts_at_text=str(item.starts_at),
        dataset_id=item.dataset_id,
        watermark=str(item.watermark),
        notes=item.notes,
        rate=format(item.rate, ".2f"),
        active_text=f"{item.active}",
        sequence=str(item.sequence),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_digest_views(items: list[DeadLetterDigest]) -> list[DeadLetterDigestView]:
    views: list[DeadLetterDigestView] = []
    for item in items:
        views.append(to_dead_letter_digest_view(item))
    return views


def sum_dead_letter_digest_view(view: DeadLetterDigestView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_watermark = int(view.watermark)
    parsed_rate = float(view.rate)
    return float(parsed_starts_at) + float(parsed_watermark) + parsed_rate


@dataclass
class DeadLetterDigestManager:
    """Moves dead letter digests through their life cycle and keeps a journal of what it did."""

    store: DeadLetterDigestStore
    validator: DeadLetterDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_dead_letter_digest_manager(store: DeadLetterDigestStore, clock: Clock) -> DeadLetterDigestManager:
    return DeadLetterDigestManager(
        store=store,
        validator=default_dead_letter_digest_validator(),
        clock=clock,
        journal=[],
    )


def dead_letter_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dead_letter_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90784.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90784.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dead_letter_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
