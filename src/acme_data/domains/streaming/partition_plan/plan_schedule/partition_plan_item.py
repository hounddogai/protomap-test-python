"""Partition plan items: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class PartitionPlanItemStatus(StrEnum):
    """Where a partition plan item is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PartitionPlanItem:
    """One partition plan item, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    description: str
    score: float
    null_ratio: float
    locale: str
    checksum: str
    region: str
    watermark: int
    capacity: int
    status: PartitionPlanItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanItemStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanItemStatus) -> bool:
        match self.status:
            case PartitionPlanItemStatus.OPEN:
                return next_ == PartitionPlanItemStatus.ARCHIVED
            case PartitionPlanItemStatus.IN_REVIEW:
                match next_:
                    case PartitionPlanItemStatus.ARCHIVED:
                        return True
                return False
            case PartitionPlanItemStatus.RESOLVED:
                return next_ == PartitionPlanItemStatus.ARCHIVED
            case PartitionPlanItemStatus.REOPENED:
                match next_:
                    case PartitionPlanItemStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.capacity) + self.null_ratio, 2)

    def copy(self) -> PartitionPlanItem:
        return PartitionPlanItem(
            code=self.code,
            label=self.label,
            active=self.active,
            description=self.description,
            score=self.score,
            null_ratio=self.null_ratio,
            locale=self.locale,
            checksum=self.checksum,
            region=self.region,
            watermark=self.watermark,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_partition_plan_item(code: str, label: str) -> PartitionPlanItem:
    """Starts a partition plan item in status open."""
    return PartitionPlanItem(
        code=code,
        label=label,
        active=False,
        description="",
        score=0.0,
        null_ratio=0.0,
        locale="",
        checksum="",
        region="",
        watermark=0,
        capacity=0,
        status=PartitionPlanItemStatus.OPEN,
    )


class PartitionPlanItemRule(Protocol):
    """A rule a partition plan item must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanItem) -> list[str]: ...


@dataclass
class PartitionPlanItemLocaleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanItem) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanItemActiveGuardRule:
    limit: float

    def check(self, item: PartitionPlanItem) -> list[str]:
        if item.active and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while active"]
        return []


@dataclass
class PartitionPlanItemRequiredLabelRule:
    message: str

    def check(self, item: PartitionPlanItem) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanItemCodeLengthRule:
    max_length: int

    def check(self, item: PartitionPlanItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanItemValidator:
    """Runs every rule of a partition plan item."""

    rules: list[PartitionPlanItemRule]

    def validate(self, item: PartitionPlanItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_item_validator() -> PartitionPlanItemValidator:
    return PartitionPlanItemValidator(
        rules=[PartitionPlanItemLocaleLengthRule(max_length=32), PartitionPlanItemActiveGuardRule(limit=0.2), PartitionPlanItemRequiredLabelRule(message="partition plan item needs an entry"), PartitionPlanItemCodeLengthRule(max_length=255)],
    )


class PartitionPlanItemStore(Protocol):
    """Keeps partition plan items by code."""

    def find(self, code: str) -> PartitionPlanItem | None: ...

    def save(self, item: PartitionPlanItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanItem]: ...


@dataclass
class MemoryPartitionPlanItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanItem]
    order: list[str]

    def find(self, code: str) -> PartitionPlanItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanItem) -> None:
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

    def list(self) -> list[PartitionPlanItem]:
        out: list[PartitionPlanItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_item_store() -> PartitionPlanItemStore:
    return MemoryPartitionPlanItemStore(items={}, order=[])


@dataclass
class CachedPartitionPlanItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanItemStore
    entries: dict[str, PartitionPlanItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanItem]:
        return self.inner.list()


def new_cached_partition_plan_item_store(
    inner: MemoryPartitionPlanItemStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanItemStore:
    return CachedPartitionPlanItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PartitionPlanItemQuery:
    """Selects partition plan items. Empty fields match all."""

    locale: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanItem) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanItem]) -> list[PartitionPlanItem]:
        matched: list[PartitionPlanItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_items(
    store: PartitionPlanItemStore,
    query: PartitionPlanItemQuery,
) -> list[PartitionPlanItem]:
    return query.apply(store.list())


@dataclass
class PartitionPlanItemDesk:
    """Moves partition plan items through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanItemStore
    validator: PartitionPlanItemValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan item {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanItemStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanItemStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_partition_plan_item_desk(store: PartitionPlanItemStore, clock: Clock) -> PartitionPlanItemDesk:
    return PartitionPlanItemDesk(
        store=store,
        validator=default_partition_plan_item_validator(),
        clock=clock,
        journal=[],
    )


def normalize_partition_plan_item_code(code: str) -> str:
    """Puts a partition plan item code in its canonical PPI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPI-"):
        return clean
    return f"PPI-{clean.replace(' ', '-')}"


def merge_partition_plan_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
