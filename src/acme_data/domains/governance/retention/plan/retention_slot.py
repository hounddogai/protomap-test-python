"""Retention slots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RetentionSlotStatus(StrEnum):
    """Where a retention slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionSlot:
    """One retention slot, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    threshold: float
    attributes: dict[str, str]
    model_id: str
    summary: str
    freshness_hours: int
    notes: str
    owner_team: str
    status: RetentionSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionSlotStatus) -> bool:
        match self.status:
            case RetentionSlotStatus.PROPOSED:
                match next_:
                    case RetentionSlotStatus.WITHDRAWN:
                        return True
                return False
            case RetentionSlotStatus.APPROVED:
                return next_ == RetentionSlotStatus.WITHDRAWN
            case RetentionSlotStatus.REJECTED:
                return next_ == RetentionSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: RetentionSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'retention slot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.threshold * float(self.freshness_hours), 2)

    def copy(self) -> RetentionSlot:
        return RetentionSlot(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            threshold=self.threshold,
            attributes=self.attributes,
            model_id=self.model_id,
            summary=self.summary,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_retention_slot(code: str, title: str) -> RetentionSlot:
    """Starts a retention slot in status proposed."""
    return RetentionSlot(
        code=code,
        title=title,
        bytes_scanned=0,
        threshold=0.0,
        attributes={},
        model_id="",
        summary="",
        freshness_hours=0,
        notes="",
        owner_team="",
        status=RetentionSlotStatus.PROPOSED,
    )


class RetentionSlotRule(Protocol):
    """A rule a retention slot must pass. Check returns its problems, or none."""

    def check(self, item: RetentionSlot) -> list[str]: ...


@dataclass
class RetentionSlotAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: RetentionSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is unknown"]
        return []


@dataclass
class RetentionSlotBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RetentionSlot) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class RetentionSlotRequiredCodeRule:
    message: str

    def check(self, item: RetentionSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionSlotRequiredTitleRule:
    message: str

    def check(self, item: RetentionSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionSlotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RetentionSlot) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class RetentionSlotValidator:
    """Runs every rule of a retention slot."""

    rules: list[RetentionSlotRule]

    def validate(self, item: RetentionSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_slot_validator() -> RetentionSlotValidator:
    return RetentionSlotValidator(
        rules=[RetentionSlotAllowedSummaryRule(allowed=["weighted", "manual"]), RetentionSlotBytesScannedRangeRule(min=64, max=64), RetentionSlotRequiredCodeRule(message="retention slot needs a value"), RetentionSlotRequiredTitleRule(message="retention slot needs a value"), RetentionSlotThresholdRangeRule(min=8.2, max=2788.3)],
    )


class RetentionSlotStore(Protocol):
    """Keeps retention slots by code."""

    def find(self, code: str) -> RetentionSlot | None: ...

    def save(self, item: RetentionSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionSlot]: ...


@dataclass
class MemoryRetentionSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionSlot]
    order: list[str]

    def find(self, code: str) -> RetentionSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionSlot) -> None:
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

    def list(self) -> list[RetentionSlot]:
        out: list[RetentionSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_slot_store() -> RetentionSlotStore:
    return MemoryRetentionSlotStore(items={}, order=[])


@dataclass
class CachedRetentionSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionSlotStore
    entries: dict[str, RetentionSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionSlot]:
        return self.inner.list()


def new_cached_retention_slot_store(inner: MemoryRetentionSlotStore, ttl: int, clock: Clock) -> RetentionSlotStore:
    return CachedRetentionSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionSlotQuery:
    """Selects retention slots. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionSlot]) -> list[RetentionSlot]:
        matched: list[RetentionSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_slots(store: RetentionSlotStore, query: RetentionSlotQuery) -> list[RetentionSlot]:
    return query.apply(store.list())


@dataclass
class RetentionSlotView:
    """How screens and exports show a retention slot."""

    code_text: str
    title: str
    bytes_scanned: str
    threshold_text: str
    model_id: str
    summary: str
    freshness_hours_text: str
    notes: str
    owner_team: str
    status_label: str


def to_retention_slot_view(item: RetentionSlot) -> RetentionSlotView:
    return RetentionSlotView(
        code_text=item.code,
        title=truncate(item.title, 120),
        bytes_scanned=str(item.bytes_scanned),
        threshold_text=format(item.threshold, ".2f"),
        model_id=item.model_id,
        summary=item.summary,
        freshness_hours_text=str(item.freshness_hours),
        notes=truncate(item.notes, 64),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_retention_slot_views(items: list[RetentionSlot]) -> list[RetentionSlotView]:
    views: list[RetentionSlotView] = []
    for item in items:
        views.append(to_retention_slot_view(item))
    return views


def sum_retention_slot_view(view: RetentionSlotView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_threshold = float(view.threshold_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_bytes_scanned) + parsed_threshold + float(parsed_freshness_hours)


@dataclass
class RetentionSlotWorkflow:
    """Moves retention slots through their life cycle and keeps a journal of what it did."""

    store: RetentionSlotStore
    validator: RetentionSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_retention_slot_workflow(store: RetentionSlotStore, clock: Clock) -> RetentionSlotWorkflow:
    return RetentionSlotWorkflow(store=store, validator=default_retention_slot_validator(), clock=clock, journal=[])


def probe_retention_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def retention_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95881.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95881.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_retention_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
