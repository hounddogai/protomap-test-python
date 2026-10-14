"""Tag policy slots: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TagPolicySlotStatus(StrEnum):
    """Where a tag policy slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TagPolicySlot:
    """One tag policy slot, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    quantity: int
    reviewer: str
    batch_size: int
    description: str
    row_count: int
    status: TagPolicySlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicySlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TagPolicySlotStatus) -> bool:
        match self.status:
            case TagPolicySlotStatus.DRAFT:
                return next_ == TagPolicySlotStatus.ACTIVE
            case TagPolicySlotStatus.PENDING:
                match next_:
                    case TagPolicySlotStatus.CLOSED:
                        return True
                return False
            case TagPolicySlotStatus.ACTIVE:
                match next_:
                    case TagPolicySlotStatus.CLOSED:
                        return True
                return False
            case TagPolicySlotStatus.SUSPENDED:
                match next_:
                    case TagPolicySlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicySlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tag policy slot'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.row_count) * float(self.quantity), 2)

    def copy(self) -> TagPolicySlot:
        return TagPolicySlot(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            quantity=self.quantity,
            reviewer=self.reviewer,
            batch_size=self.batch_size,
            description=self.description,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_slot(code: str, title: str) -> TagPolicySlot:
    """Starts a tag policy slot in status draft."""
    return TagPolicySlot(
        code=code,
        title=title,
        sample_rate=0.0,
        quantity=0,
        reviewer="",
        batch_size=0,
        description="",
        row_count=0,
        status=TagPolicySlotStatus.DRAFT,
    )


class TagPolicySlotRule(Protocol):
    """A rule a tag policy slot must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicySlot) -> list[str]: ...


@dataclass
class TagPolicySlotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicySlot) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicySlotRequiredTitleRule:
    message: str

    def check(self, item: TagPolicySlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicySlotRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicySlot) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class TagPolicySlotRequiredReviewerRule:
    message: str

    def check(self, item: TagPolicySlot) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicySlotReviewerLengthRule:
    max_length: int

    def check(self, item: TagPolicySlot) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicySlotCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicySlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicySlotValidator:
    """Runs every rule of a tag policy slot."""

    rules: list[TagPolicySlotRule]

    def validate(self, item: TagPolicySlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicySlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicySlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_slot_validator() -> TagPolicySlotValidator:
    return TagPolicySlotValidator(
        rules=[TagPolicySlotQuantityRangeRule(min=16, max=64), TagPolicySlotRequiredTitleRule(message="tag policy slot needs an entry"), TagPolicySlotRowCountRangeRule(min=80, max=3600), TagPolicySlotRequiredReviewerRule(message="tag policy slot needs a value"), TagPolicySlotReviewerLengthRule(max_length=86400), TagPolicySlotCodeLengthRule(max_length=1000)],
    )


class TagPolicySlotStore(Protocol):
    """Keeps tag policy slots by code."""

    def find(self, code: str) -> TagPolicySlot | None: ...

    def save(self, item: TagPolicySlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicySlot]: ...


@dataclass
class MemoryTagPolicySlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicySlot]
    order: list[str]

    def find(self, code: str) -> TagPolicySlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicySlot) -> None:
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

    def list(self) -> list[TagPolicySlot]:
        out: list[TagPolicySlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_slot_store() -> TagPolicySlotStore:
    return MemoryTagPolicySlotStore(items={}, order=[])


@dataclass
class CachedTagPolicySlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicySlotStore
    entries: dict[str, TagPolicySlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicySlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicySlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicySlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicySlot]:
        return self.inner.list()


def new_cached_tag_policy_slot_store(inner: MemoryTagPolicySlotStore, ttl: int, clock: Clock) -> TagPolicySlotStore:
    return CachedTagPolicySlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicySlotQuery:
    """Selects tag policy slots. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicySlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicySlot]) -> list[TagPolicySlot]:
        matched: list[TagPolicySlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_slots(store: TagPolicySlotStore, query: TagPolicySlotQuery) -> list[TagPolicySlot]:
    return query.apply(store.list())


@dataclass
class TagPolicySlotWorkflow:
    """Moves tag policy slots through their life cycle and keeps a journal of what it did."""

    store: TagPolicySlotStore
    validator: TagPolicySlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicySlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicySlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_tag_policy_slot_workflow(store: TagPolicySlotStore, clock: Clock) -> TagPolicySlotWorkflow:
    return TagPolicySlotWorkflow(
        store=store,
        validator=default_tag_policy_slot_validator(),
        clock=clock,
        journal=[],
    )


def merge_tag_policy_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tag_policy_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
