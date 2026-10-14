"""Manual retention adjustments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualRetentionAdjustmentStatus(StrEnum):
    """Where a manual retention adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualRetentionAdjustment:
    """A manual retention adjustment as the retention team keeps it."""

    code: str
    label: str
    expires_at: int
    category: str
    amount: float
    contact_email: str
    window_days: int
    attributes: dict[str, str]
    status: ManualRetentionAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRetentionAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualRetentionAdjustmentStatus) -> bool:
        match self.status:
            case ManualRetentionAdjustmentStatus.PLANNED:
                return next_ == ManualRetentionAdjustmentStatus.SCHEDULED
            case ManualRetentionAdjustmentStatus.SCHEDULED:
                return next_ == ManualRetentionAdjustmentStatus.COMPLETED or next_ == ManualRetentionAdjustmentStatus.CANCELLED
            case ManualRetentionAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case ManualRetentionAdjustmentStatus.COMPLETED | ManualRetentionAdjustmentStatus.CANCELLED:
                        return True
                return False
            case ManualRetentionAdjustmentStatus.COMPLETED:
                match next_:
                    case ManualRetentionAdjustmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualRetentionAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual retention adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(self.amount * float(self.window_days), 2)

    def copy(self) -> ManualRetentionAdjustment:
        return ManualRetentionAdjustment(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            category=self.category,
            amount=self.amount,
            contact_email=self.contact_email,
            window_days=self.window_days,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_retention_adjustment(code: str, label: str) -> ManualRetentionAdjustment:
    """Starts a manual retention adjustment in status planned."""
    return ManualRetentionAdjustment(
        code=code,
        label=label,
        expires_at=0,
        category="",
        amount=0.0,
        contact_email="",
        window_days=0,
        attributes={},
        status=ManualRetentionAdjustmentStatus.PLANNED,
    )


class ManualRetentionAdjustmentRule(Protocol):
    """A rule a manual retention adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ManualRetentionAdjustment) -> list[str]: ...


@dataclass
class ManualRetentionAdjustmentAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: ManualRetentionAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is below minimum"]
        return []


@dataclass
class ManualRetentionAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ManualRetentionAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualRetentionAdjustmentRequiredCategoryRule:
    message: str

    def check(self, item: ManualRetentionAdjustment) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRetentionAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ManualRetentionAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRetentionAdjustmentWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualRetentionAdjustment) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualRetentionAdjustmentValidator:
    """Runs every rule of a manual retention adjustment."""

    rules: list[ManualRetentionAdjustmentRule]

    def validate(self, item: ManualRetentionAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualRetentionAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRetentionAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_retention_adjustment_validator() -> ManualRetentionAdjustmentValidator:
    return ManualRetentionAdjustmentValidator(
        rules=[ManualRetentionAdjustmentAllowedCategoryRule(allowed=["global", "primary"]), ManualRetentionAdjustmentCodePrefixRule(prefix="X"), ManualRetentionAdjustmentRequiredCategoryRule(message="manual retention adjustment needs this field"), ManualRetentionAdjustmentCodeLengthRule(max_length=3600), ManualRetentionAdjustmentWindowDaysRangeRule(min=64, max=255)],
    )


class ManualRetentionAdjustmentStore(Protocol):
    """Keeps manual retention adjustments by code."""

    def find(self, code: str) -> ManualRetentionAdjustment | None: ...

    def save(self, item: ManualRetentionAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRetentionAdjustment]: ...


@dataclass
class MemoryManualRetentionAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRetentionAdjustment]
    order: list[str]

    def find(self, code: str) -> ManualRetentionAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRetentionAdjustment) -> None:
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

    def list(self) -> list[ManualRetentionAdjustment]:
        out: list[ManualRetentionAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_retention_adjustment_store() -> ManualRetentionAdjustmentStore:
    return MemoryManualRetentionAdjustmentStore(items={}, order=[])


@dataclass
class CachedManualRetentionAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRetentionAdjustmentStore
    entries: dict[str, ManualRetentionAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRetentionAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRetentionAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRetentionAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRetentionAdjustment]:
        return self.inner.list()


def new_cached_manual_retention_adjustment_store(
    inner: MemoryManualRetentionAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ManualRetentionAdjustmentStore:
    return CachedManualRetentionAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRetentionAdjustmentQuery:
    """Selects manual retention adjustments. Empty fields match all."""

    category: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRetentionAdjustment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRetentionAdjustment]) -> list[ManualRetentionAdjustment]:
        matched: list[ManualRetentionAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_retention_adjustments(
    store: ManualRetentionAdjustmentStore,
    query: ManualRetentionAdjustmentQuery,
) -> list[ManualRetentionAdjustment]:
    return query.apply(store.list())


@dataclass
class ManualRetentionAdjustmentWorkflow:
    """Moves manual retention adjustments through their life cycle and keeps a journal of what it did."""

    store: ManualRetentionAdjustmentStore
    validator: ManualRetentionAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual retention adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualRetentionAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual retention adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualRetentionAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_retention_adjustment_workflow(
    store: ManualRetentionAdjustmentStore,
    clock: Clock,
) -> ManualRetentionAdjustmentWorkflow:
    return ManualRetentionAdjustmentWorkflow(
        store=store,
        validator=default_manual_retention_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def normalize_manual_retention_adjustment_code(code: str) -> str:
    """Puts a manual retention adjustment code in its canonical MRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRA-"):
        return clean
    return f"MRA-{clean.replace(' ', '-')}"


def manual_retention_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_manual_retention_adjustment(score: float) -> str:
    """Names the band a manual retention adjustment score falls in."""
    if score < 9.1:
        return "minimal"
    if score < 83.6:
        return "medium"
    return "high"


def merge_manual_retention_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
