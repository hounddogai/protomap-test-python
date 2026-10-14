"""Pending quarantine slots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingQuarantineSlotStatus(StrEnum):
    """Where a pending quarantine slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingQuarantineSlot:
    """A pending quarantine slot as the quarantine team keeps it."""

    code: str
    label: str
    segment: str
    visible: bool
    checksum: str
    ratio: float
    discount: float
    status: PendingQuarantineSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQuarantineSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingQuarantineSlotStatus) -> bool:
        match self.status:
            case PendingQuarantineSlotStatus.OPEN:
                return next_ == PendingQuarantineSlotStatus.IN_REVIEW or next_ == PendingQuarantineSlotStatus.REOPENED
            case PendingQuarantineSlotStatus.IN_REVIEW:
                match next_:
                    case PendingQuarantineSlotStatus.RESOLVED | PendingQuarantineSlotStatus.REOPENED:
                        return True
                return False
            case PendingQuarantineSlotStatus.RESOLVED:
                match next_:
                    case PendingQuarantineSlotStatus.ARCHIVED:
                        return True
                return False
            case PendingQuarantineSlotStatus.REOPENED:
                match next_:
                    case PendingQuarantineSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQuarantineSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending quarantine slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending quarantine slot'} {self.code}"

    def projected_total(self) -> float:
        return round(self.ratio + self.discount, 2)

    def copy(self) -> PendingQuarantineSlot:
        return PendingQuarantineSlot(
            code=self.code,
            label=self.label,
            segment=self.segment,
            visible=self.visible,
            checksum=self.checksum,
            ratio=self.ratio,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_quarantine_slot(code: str, label: str) -> PendingQuarantineSlot:
    """Starts a pending quarantine slot in status open."""
    return PendingQuarantineSlot(
        code=code,
        label=label,
        segment="",
        visible=False,
        checksum="",
        ratio=0.0,
        discount=0.0,
        status=PendingQuarantineSlotStatus.OPEN,
    )


class PendingQuarantineSlotRule(Protocol):
    """A rule a pending quarantine slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingQuarantineSlot) -> list[str]: ...


@dataclass
class PendingQuarantineSlotRequiredCodeRule:
    message: str

    def check(self, item: PendingQuarantineSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQuarantineSlotRequiredSegmentRule:
    message: str

    def check(self, item: PendingQuarantineSlot) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQuarantineSlotRequiredLabelRule:
    message: str

    def check(self, item: PendingQuarantineSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQuarantineSlotValidator:
    """Runs every rule of a pending quarantine slot."""

    rules: list[PendingQuarantineSlotRule]

    def validate(self, item: PendingQuarantineSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingQuarantineSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQuarantineSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_quarantine_slot_validator() -> PendingQuarantineSlotValidator:
    return PendingQuarantineSlotValidator(
        rules=[PendingQuarantineSlotRequiredCodeRule(message="pending quarantine slot needs an entry"), PendingQuarantineSlotRequiredSegmentRule(message="pending quarantine slot needs an entry"), PendingQuarantineSlotRequiredLabelRule(message="pending quarantine slot needs an entry")],
    )


class PendingQuarantineSlotStore(Protocol):
    """Keeps pending quarantine slots by code."""

    def find(self, code: str) -> PendingQuarantineSlot | None: ...

    def save(self, item: PendingQuarantineSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQuarantineSlot]: ...


@dataclass
class MemoryPendingQuarantineSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQuarantineSlot]
    order: list[str]

    def find(self, code: str) -> PendingQuarantineSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQuarantineSlot) -> None:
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

    def list(self) -> list[PendingQuarantineSlot]:
        out: list[PendingQuarantineSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_quarantine_slot_store() -> PendingQuarantineSlotStore:
    return MemoryPendingQuarantineSlotStore(items={}, order=[])


@dataclass
class CachedPendingQuarantineSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQuarantineSlotStore
    entries: dict[str, PendingQuarantineSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQuarantineSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQuarantineSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQuarantineSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQuarantineSlot]:
        return self.inner.list()


def new_cached_pending_quarantine_slot_store(
    inner: MemoryPendingQuarantineSlotStore,
    ttl: int,
    clock: Clock,
) -> PendingQuarantineSlotStore:
    return CachedPendingQuarantineSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQuarantineSlotQuery:
    """Selects pending quarantine slots. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQuarantineSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQuarantineSlot]) -> list[PendingQuarantineSlot]:
        matched: list[PendingQuarantineSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_quarantine_slots(
    store: PendingQuarantineSlotStore,
    query: PendingQuarantineSlotQuery,
) -> list[PendingQuarantineSlot]:
    return query.apply(store.list())


@dataclass
class PendingQuarantineSlotReport:
    """Totals of pending quarantine slots by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_pending_quarantine_slot_report(
    title: str,
    items: list[PendingQuarantineSlot],
    clock: Clock,
) -> PendingQuarantineSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingQuarantineSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingQuarantineSlotManager:
    """Moves pending quarantine slots through their life cycle and keeps a journal of what it did."""

    store: PendingQuarantineSlotStore
    validator: PendingQuarantineSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending quarantine slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQuarantineSlotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending quarantine slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQuarantineSlotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_quarantine_slot_manager(
    store: PendingQuarantineSlotStore,
    clock: Clock,
) -> PendingQuarantineSlotManager:
    return PendingQuarantineSlotManager(
        store=store,
        validator=default_pending_quarantine_slot_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_quarantine_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-quarantine-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_quarantine_slot(score: float) -> str:
    """Names the band a pending quarantine slot score falls in."""
    if score < 48.4:
        return "critical"
    if score < 70.8:
        return "low"
    if score < 90.6:
        return "elevated"
    return "ok"
