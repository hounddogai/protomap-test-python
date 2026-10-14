"""Capped notebook slots: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.snapshot_review.regional_snapshot_review import RegionalSnapshotReview
from acme_data.domains.notebooks.snapshot.snapshot_review.rolling_snapshot_notice import (
    classify_rolling_snapshot_notice,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedNotebookSlotStatus(StrEnum):
    """Where a capped notebook slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedNotebookSlot:
    """The record of a capped notebook slot and its current status."""

    code: str
    title: str
    locale: str
    rate: float
    watermark: int
    score: float
    cost: float
    status: CappedNotebookSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedNotebookSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedNotebookSlotStatus) -> bool:
        match self.status:
            case CappedNotebookSlotStatus.PROPOSED:
                match next_:
                    case CappedNotebookSlotStatus.REJECTED | CappedNotebookSlotStatus.WITHDRAWN:
                        return True
                return False
            case CappedNotebookSlotStatus.APPROVED:
                return next_ == CappedNotebookSlotStatus.REJECTED or next_ == CappedNotebookSlotStatus.WITHDRAWN
            case CappedNotebookSlotStatus.REJECTED:
                return next_ == CappedNotebookSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedNotebookSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped notebook slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(self.cost + self.rate, 2)

    def copy(self) -> CappedNotebookSlot:
        return CappedNotebookSlot(
            code=self.code,
            title=self.title,
            locale=self.locale,
            rate=self.rate,
            watermark=self.watermark,
            score=self.score,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_notebook_slot(code: str, title: str) -> CappedNotebookSlot:
    """Starts a capped notebook slot in status proposed."""
    return CappedNotebookSlot(
        code=code,
        title=title,
        locale="",
        rate=0.0,
        watermark=0,
        score=0.0,
        cost=0.0,
        status=CappedNotebookSlotStatus.PROPOSED,
    )


class CappedNotebookSlotRule(Protocol):
    """A rule a capped notebook slot must pass. Check returns its problems, or none."""

    def check(self, item: CappedNotebookSlot) -> list[str]: ...


@dataclass
class CappedNotebookSlotAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: CappedNotebookSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is above maximum"]
        return []


@dataclass
class CappedNotebookSlotRequiredCodeRule:
    message: str

    def check(self, item: CappedNotebookSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedNotebookSlotCodeLengthRule:
    max_length: int

    def check(self, item: CappedNotebookSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedNotebookSlotRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedNotebookSlot) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CappedNotebookSlotScoreRangeRule:
    min: float
    max: float

    def check(self, item: CappedNotebookSlot) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedNotebookSlotValidator:
    """Runs every rule of a capped notebook slot."""

    rules: list[CappedNotebookSlotRule]

    def validate(self, item: CappedNotebookSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedNotebookSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedNotebookSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_notebook_slot_validator() -> CappedNotebookSlotValidator:
    return CappedNotebookSlotValidator(
        rules=[CappedNotebookSlotAllowedLocaleRule(allowed=["primary", "batched"]), CappedNotebookSlotRequiredCodeRule(message="capped notebook slot needs a value"), CappedNotebookSlotCodeLengthRule(max_length=86400), CappedNotebookSlotRateRangeRule(min=1.2, max=2587.2), CappedNotebookSlotScoreRangeRule(min=7.0, max=1177.3)],
    )


class CappedNotebookSlotStore(Protocol):
    """Keeps capped notebook slots by code."""

    def find(self, code: str) -> CappedNotebookSlot | None: ...

    def save(self, item: CappedNotebookSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedNotebookSlot]: ...


@dataclass
class MemoryCappedNotebookSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedNotebookSlot]
    order: list[str]

    def find(self, code: str) -> CappedNotebookSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedNotebookSlot) -> None:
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

    def list(self) -> list[CappedNotebookSlot]:
        out: list[CappedNotebookSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_notebook_slot_store() -> CappedNotebookSlotStore:
    return MemoryCappedNotebookSlotStore(items={}, order=[])


@dataclass
class CachedCappedNotebookSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedNotebookSlotStore
    entries: dict[str, CappedNotebookSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedNotebookSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedNotebookSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedNotebookSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedNotebookSlot]:
        return self.inner.list()


def new_cached_capped_notebook_slot_store(
    inner: MemoryCappedNotebookSlotStore,
    ttl: int,
    clock: Clock,
) -> CappedNotebookSlotStore:
    return CachedCappedNotebookSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedNotebookSlotQuery:
    """Selects capped notebook slots. Empty fields match all."""

    locale: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedNotebookSlot) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedNotebookSlot]) -> list[CappedNotebookSlot]:
        matched: list[CappedNotebookSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_notebook_slots(
    store: CappedNotebookSlotStore,
    query: CappedNotebookSlotQuery,
) -> list[CappedNotebookSlot]:
    return query.apply(store.list())


@dataclass
class CappedNotebookSlotDesk:
    """Moves capped notebook slots through their life cycle and keeps a journal of what it did."""

    store: CappedNotebookSlotStore
    validator: CappedNotebookSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedNotebookSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedNotebookSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_capped_notebook_slot_desk(store: CappedNotebookSlotStore, clock: Clock) -> CappedNotebookSlotDesk:
    return CappedNotebookSlotDesk(
        store=store,
        validator=default_capped_notebook_slot_validator(),
        clock=clock,
        journal=[],
    )


def probe_capped_notebook_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-notebook-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_notebook_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_snapshot_reviews_for_slot(items: list[RegionalSnapshotReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_capped_notebook_slots_from_review(items: list[RegionalSnapshotReview]) -> list[CappedNotebookSlot]:
    out: list[CappedNotebookSlot] = []
    for item in items:
        derived = new_capped_notebook_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_capped_notebook_slot(item: CappedNotebookSlot) -> str:
    return classify_rolling_snapshot_notice(item.projected_value())
