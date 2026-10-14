"""Manual backfill mappings: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualBackfillMappingStatus(StrEnum):
    """Where a manual backfill mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualBackfillMapping:
    """One manual backfill mapping, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    created_at: int
    pinned: bool
    approved: bool
    status: ManualBackfillMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillMappingStatus) -> bool:
        match self.status:
            case ManualBackfillMappingStatus.DRAFT:
                return next_ == ManualBackfillMappingStatus.CLOSED
            case ManualBackfillMappingStatus.PENDING:
                return next_ == ManualBackfillMappingStatus.SUSPENDED
            case ManualBackfillMappingStatus.ACTIVE:
                match next_:
                    case ManualBackfillMappingStatus.SUSPENDED | ManualBackfillMappingStatus.CLOSED:
                        return True
                return False
            case ManualBackfillMappingStatus.SUSPENDED:
                return next_ == ManualBackfillMappingStatus.CLOSED
        return False

    def move_to(self, next_: ManualBackfillMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> ManualBackfillMapping:
        return ManualBackfillMapping(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            created_at=self.created_at,
            pinned=self.pinned,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_backfill_mapping(code: str, title: str) -> ManualBackfillMapping:
    """Starts a manual backfill mapping in status draft."""
    return ManualBackfillMapping(
        code=code,
        title=title,
        reviewer="",
        created_at=0,
        pinned=False,
        approved=False,
        status=ManualBackfillMappingStatus.DRAFT,
    )


class ManualBackfillMappingRule(Protocol):
    """A rule a manual backfill mapping must pass. Check returns its problems, or none."""

    def check(self, item: ManualBackfillMapping) -> list[str]: ...


@dataclass
class ManualBackfillMappingTitleLengthRule:
    max_length: int

    def check(self, item: ManualBackfillMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualBackfillMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualBackfillMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ManualBackfillMappingCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualBackfillMapping) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualBackfillMappingRequiredTitleRule:
    message: str

    def check(self, item: ManualBackfillMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillMappingRequiredCodeRule:
    message: str

    def check(self, item: ManualBackfillMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillMappingValidator:
    """Runs every rule of a manual backfill mapping."""

    rules: list[ManualBackfillMappingRule]

    def validate(self, item: ManualBackfillMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualBackfillMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBackfillMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_backfill_mapping_validator() -> ManualBackfillMappingValidator:
    return ManualBackfillMappingValidator(
        rules=[ManualBackfillMappingTitleLengthRule(max_length=3600), ManualBackfillMappingAllowedCodeRule(allowed=["adaptive", "legacy", "adaptive"]), ManualBackfillMappingCreatedAtRangeRule(min=16, max=255), ManualBackfillMappingRequiredTitleRule(message="manual backfill mapping needs an entry"), ManualBackfillMappingRequiredCodeRule(message="manual backfill mapping needs this field")],
    )


class ManualBackfillMappingStore(Protocol):
    """Keeps manual backfill mappings by code."""

    def find(self, code: str) -> ManualBackfillMapping | None: ...

    def save(self, item: ManualBackfillMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBackfillMapping]: ...


@dataclass
class MemoryManualBackfillMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBackfillMapping]
    order: list[str]

    def find(self, code: str) -> ManualBackfillMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBackfillMapping) -> None:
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

    def list(self) -> list[ManualBackfillMapping]:
        out: list[ManualBackfillMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_backfill_mapping_store() -> ManualBackfillMappingStore:
    return MemoryManualBackfillMappingStore(items={}, order=[])


@dataclass
class CachedManualBackfillMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBackfillMappingStore
    entries: dict[str, ManualBackfillMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBackfillMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBackfillMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBackfillMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBackfillMapping]:
        return self.inner.list()


def new_cached_manual_backfill_mapping_store(
    inner: MemoryManualBackfillMappingStore,
    ttl: int,
    clock: Clock,
) -> ManualBackfillMappingStore:
    return CachedManualBackfillMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBackfillMappingQuery:
    """Selects manual backfill mappings. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBackfillMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBackfillMapping]) -> list[ManualBackfillMapping]:
        matched: list[ManualBackfillMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_backfill_mappings(
    store: ManualBackfillMappingStore,
    query: ManualBackfillMappingQuery,
) -> list[ManualBackfillMapping]:
    return query.apply(store.list())


@dataclass
class ManualBackfillMappingReport:
    """Totals of manual backfill mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_backfill_mapping_report(
    title: str,
    items: list[ManualBackfillMapping],
    clock: Clock,
) -> ManualBackfillMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualBackfillMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualBackfillMappingDesk:
    """Moves manual backfill mappings through their life cycle and keeps a journal of what it did."""

    store: ManualBackfillMappingStore
    validator: ManualBackfillMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualBackfillMappingStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualBackfillMappingStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_backfill_mapping_desk(store: ManualBackfillMappingStore, clock: Clock) -> ManualBackfillMappingDesk:
    return ManualBackfillMappingDesk(
        store=store,
        validator=default_manual_backfill_mapping_validator(),
        clock=clock,
        journal=[],
    )


def manual_backfill_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46759.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46759.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_backfill_mapping_code(code: str) -> str:
    """Puts a manual backfill mapping code in its canonical MBM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MBM-"):
        return clean
    return f"MBM-{clean.replace(' ', '-')}"


def probe_manual_backfill_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-backfill-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
