"""Retention cycles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class RetentionCycleStatus(StrEnum):
    """Where a retention cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RetentionCycle:
    """One retention cycle, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    watermark: int
    threshold: float
    archived: bool
    column: str
    status: RetentionCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RetentionCycleStatus) -> bool:
        match self.status:
            case RetentionCycleStatus.IDLE:
                match next_:
                    case RetentionCycleStatus.DRAINING | RetentionCycleStatus.STOPPED:
                        return True
                return False
            case RetentionCycleStatus.WARMING:
                return next_ == RetentionCycleStatus.READY or next_ == RetentionCycleStatus.STOPPED
            case RetentionCycleStatus.READY:
                return next_ == RetentionCycleStatus.DRAINING
            case RetentionCycleStatus.DRAINING:
                return next_ == RetentionCycleStatus.STOPPED
        return False

    def move_to(self, next_: RetentionCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(float(self.watermark) + self.threshold, 2)

    def copy(self) -> RetentionCycle:
        return RetentionCycle(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            watermark=self.watermark,
            threshold=self.threshold,
            archived=self.archived,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_retention_cycle(code: str, label: str) -> RetentionCycle:
    """Starts a retention cycle in status idle."""
    return RetentionCycle(
        code=code,
        label=label,
        attributes={},
        watermark=0,
        threshold=0.0,
        archived=False,
        column="",
        status=RetentionCycleStatus.IDLE,
    )


class RetentionCycleRule(Protocol):
    """A rule a retention cycle must pass. Check returns its problems, or none."""

    def check(self, item: RetentionCycle) -> list[str]: ...


@dataclass
class RetentionCycleRequiredColumnRule:
    message: str

    def check(self, item: RetentionCycle) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionCycleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RetentionCycle) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class RetentionCycleCodeLengthRule:
    max_length: int

    def check(self, item: RetentionCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionCycleCodePrefixRule:
    prefix: str

    def check(self, item: RetentionCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionCycleValidator:
    """Runs every rule of a retention cycle."""

    rules: list[RetentionCycleRule]

    def validate(self, item: RetentionCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_cycle_validator() -> RetentionCycleValidator:
    return RetentionCycleValidator(
        rules=[RetentionCycleRequiredColumnRule(message="retention cycle needs this field"), RetentionCycleThresholdRangeRule(min=5.5, max=365.4), RetentionCycleCodeLengthRule(max_length=3600), RetentionCycleCodePrefixRule(prefix="Q")],
    )


class RetentionCycleStore(Protocol):
    """Keeps retention cycles by code."""

    def find(self, code: str) -> RetentionCycle | None: ...

    def save(self, item: RetentionCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionCycle]: ...


@dataclass
class MemoryRetentionCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionCycle]
    order: list[str]

    def find(self, code: str) -> RetentionCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionCycle) -> None:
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

    def list(self) -> list[RetentionCycle]:
        out: list[RetentionCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_cycle_store() -> RetentionCycleStore:
    return MemoryRetentionCycleStore(items={}, order=[])


@dataclass
class CachedRetentionCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionCycleStore
    entries: dict[str, RetentionCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionCycle]:
        return self.inner.list()


def new_cached_retention_cycle_store(
    inner: MemoryRetentionCycleStore,
    ttl: int,
    clock: Clock,
) -> RetentionCycleStore:
    return CachedRetentionCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionCycleQuery:
    """Selects retention cycles. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionCycle]) -> list[RetentionCycle]:
        matched: list[RetentionCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_cycles(store: RetentionCycleStore, query: RetentionCycleQuery) -> list[RetentionCycle]:
    return query.apply(store.list())


@dataclass
class RetentionCycleView:
    """How screens and exports show a retention cycle."""

    code: str
    label_text: str
    watermark: str
    threshold: str
    archived_text: str
    column: str
    status_label: str


def to_retention_cycle_view(item: RetentionCycle) -> RetentionCycleView:
    return RetentionCycleView(
        code=truncate(item.code, 120),
        label_text=item.label,
        watermark=str(item.watermark),
        threshold=format(item.threshold, ".2f"),
        archived_text=f"{item.archived}",
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_retention_cycle_views(items: list[RetentionCycle]) -> list[RetentionCycleView]:
    views: list[RetentionCycleView] = []
    for item in items:
        views.append(to_retention_cycle_view(item))
    return views


def sum_retention_cycle_view(view: RetentionCycleView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_threshold = float(view.threshold)
    return float(parsed_watermark) + parsed_threshold


@dataclass
class RetentionCycleManager:
    """Moves retention cycles through their life cycle and keeps a journal of what it did."""

    store: RetentionCycleStore
    validator: RetentionCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionCycleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionCycleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_retention_cycle_manager(store: RetentionCycleStore, clock: Clock) -> RetentionCycleManager:
    return RetentionCycleManager(
        store=store,
        validator=default_retention_cycle_validator(),
        clock=clock,
        journal=[],
    )


def retention_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63714.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63714.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_retention_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
