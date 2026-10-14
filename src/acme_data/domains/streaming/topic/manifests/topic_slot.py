"""Topic slots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TopicSlotStatus(StrEnum):
    """Where a topic slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicSlot:
    """A topic slot as the topic team keeps it."""

    code: str
    name: str
    weight: float
    row_count: int
    ends_at: int
    floor_value: float
    grace_days: int
    budget: float
    created_at: int
    updated_at: int
    status: TopicSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicSlotStatus) -> bool:
        match self.status:
            case TopicSlotStatus.PROPOSED:
                return next_ == TopicSlotStatus.APPROVED or next_ == TopicSlotStatus.WITHDRAWN
            case TopicSlotStatus.APPROVED:
                return next_ == TopicSlotStatus.REJECTED or next_ == TopicSlotStatus.WITHDRAWN
            case TopicSlotStatus.REJECTED:
                match next_:
                    case TopicSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TopicSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'topic slot'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.updated_at) - self.floor_value, 2)

    def copy(self) -> TopicSlot:
        return TopicSlot(
            code=self.code,
            name=self.name,
            weight=self.weight,
            row_count=self.row_count,
            ends_at=self.ends_at,
            floor_value=self.floor_value,
            grace_days=self.grace_days,
            budget=self.budget,
            created_at=self.created_at,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_topic_slot(code: str, name: str) -> TopicSlot:
    """Starts a topic slot in status proposed."""
    return TopicSlot(
        code=code,
        name=name,
        weight=0.0,
        row_count=0,
        ends_at=0,
        floor_value=0.0,
        grace_days=0,
        budget=0.0,
        created_at=0,
        updated_at=0,
        status=TopicSlotStatus.PROPOSED,
    )


class TopicSlotRule(Protocol):
    """A rule a topic slot must pass. Check returns its problems, or none."""

    def check(self, item: TopicSlot) -> list[str]: ...


@dataclass
class TopicSlotWeightRangeRule:
    min: float
    max: float

    def check(self, item: TopicSlot) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicSlotRequiredCodeRule:
    message: str

    def check(self, item: TopicSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicSlotCodeLengthRule:
    max_length: int

    def check(self, item: TopicSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicSlotRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TopicSlot) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicSlotNameLengthRule:
    max_length: int

    def check(self, item: TopicSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicSlotValidator:
    """Runs every rule of a topic slot."""

    rules: list[TopicSlotRule]

    def validate(self, item: TopicSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_slot_validator() -> TopicSlotValidator:
    return TopicSlotValidator(
        rules=[TopicSlotWeightRangeRule(min=5.4, max=363.0), TopicSlotRequiredCodeRule(message="topic slot needs this field"), TopicSlotCodeLengthRule(max_length=1000), TopicSlotRowCountRangeRule(min=16, max=120), TopicSlotNameLengthRule(max_length=80)],
    )


class TopicSlotStore(Protocol):
    """Keeps topic slots by code."""

    def find(self, code: str) -> TopicSlot | None: ...

    def save(self, item: TopicSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicSlot]: ...


@dataclass
class MemoryTopicSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicSlot]
    order: list[str]

    def find(self, code: str) -> TopicSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicSlot) -> None:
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

    def list(self) -> list[TopicSlot]:
        out: list[TopicSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_slot_store() -> TopicSlotStore:
    return MemoryTopicSlotStore(items={}, order=[])


@dataclass
class CachedTopicSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicSlotStore
    entries: dict[str, TopicSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicSlot]:
        return self.inner.list()


def new_cached_topic_slot_store(inner: MemoryTopicSlotStore, ttl: int, clock: Clock) -> TopicSlotStore:
    return CachedTopicSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicSlotQuery:
    """Selects topic slots. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicSlot]) -> list[TopicSlot]:
        matched: list[TopicSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_slots(store: TopicSlotStore, query: TopicSlotQuery) -> list[TopicSlot]:
    return query.apply(store.list())


@dataclass
class TopicSlotView:
    """How screens and exports show a topic slot."""

    code: str
    name: str
    weight: str
    row_count_text: str
    ends_at: str
    floor_value: str
    grace_days: str
    budget: str
    created_at: str
    updated_at_text: str
    status_label: str


def to_topic_slot_view(item: TopicSlot) -> TopicSlotView:
    return TopicSlotView(
        code=item.code,
        name=item.name,
        weight=format(item.weight, ".2f"),
        row_count_text=str(item.row_count),
        ends_at=str(item.ends_at),
        floor_value=format(item.floor_value, ".2f"),
        grace_days=str(item.grace_days),
        budget=format(item.budget, ".2f"),
        created_at=str(item.created_at),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_topic_slot_views(items: list[TopicSlot]) -> list[TopicSlotView]:
    views: list[TopicSlotView] = []
    for item in items:
        views.append(to_topic_slot_view(item))
    return views


def sum_topic_slot_view(view: TopicSlotView) -> float:
    parsed_weight = float(view.weight)
    parsed_row_count = int(view.row_count_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_weight + float(parsed_row_count) + float(parsed_ends_at)


@dataclass
class TopicSlotService:
    """Moves topic slots through their life cycle and keeps a journal of what it did."""

    store: TopicSlotStore
    validator: TopicSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_topic_slot_service(store: TopicSlotStore, clock: Clock) -> TopicSlotService:
    return TopicSlotService(store=store, validator=default_topic_slot_validator(), clock=clock, journal=[])


def topic_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_topic_slot_code(code: str) -> str:
    """Puts a topic slot code in its canonical TS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TS-"):
        return clean
    return f"TS-{clean.replace(' ', '-')}"


def topic_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def topic_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
