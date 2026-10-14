"""Sync run drafts: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.cycle.connector_checkpoint import ConnectorCheckpoint
from acme_data.domains.ingestion.connector.cycle.connector_cycle import normalize_connector_cycle_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class SyncRunDraftStatus(StrEnum):
    """Where a sync run draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SyncRunDraft:
    """A sync run draft. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    tags: list[str]
    column: str
    limit: int
    status: SyncRunDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SyncRunDraftStatus) -> bool:
        match self.status:
            case SyncRunDraftStatus.PROPOSED:
                match next_:
                    case SyncRunDraftStatus.APPROVED | SyncRunDraftStatus.WITHDRAWN:
                        return True
                return False
            case SyncRunDraftStatus.APPROVED:
                match next_:
                    case SyncRunDraftStatus.REJECTED | SyncRunDraftStatus.WITHDRAWN:
                        return True
                return False
            case SyncRunDraftStatus.REJECTED:
                return next_ == SyncRunDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: SyncRunDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> SyncRunDraft:
        return SyncRunDraft(
            code=self.code,
            label=self.label,
            name=self.name,
            tags=self.tags,
            column=self.column,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_sync_run_draft(code: str, label: str) -> SyncRunDraft:
    """Starts a sync run draft in status proposed."""
    return SyncRunDraft(
        code=code,
        label=label,
        name="",
        tags=[],
        column="",
        limit=0,
        status=SyncRunDraftStatus.PROPOSED,
    )


class SyncRunDraftRule(Protocol):
    """A rule a sync run draft must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunDraft) -> list[str]: ...


@dataclass
class SyncRunDraftRequiredCodeRule:
    message: str

    def check(self, item: SyncRunDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunDraftNameLengthRule:
    max_length: int

    def check(self, item: SyncRunDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunDraftLimitRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunDraft) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class SyncRunDraftColumnLengthRule:
    max_length: int

    def check(self, item: SyncRunDraft) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunDraftValidator:
    """Runs every rule of a sync run draft."""

    rules: list[SyncRunDraftRule]

    def validate(self, item: SyncRunDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_draft_validator() -> SyncRunDraftValidator:
    return SyncRunDraftValidator(
        rules=[SyncRunDraftRequiredCodeRule(message="sync run draft needs this field"), SyncRunDraftNameLengthRule(max_length=64), SyncRunDraftLimitRangeRule(min=80, max=80), SyncRunDraftColumnLengthRule(max_length=86400)],
    )


class SyncRunDraftStore(Protocol):
    """Keeps sync run drafts by code."""

    def find(self, code: str) -> SyncRunDraft | None: ...

    def save(self, item: SyncRunDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunDraft]: ...


@dataclass
class MemorySyncRunDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunDraft]
    order: list[str]

    def find(self, code: str) -> SyncRunDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunDraft) -> None:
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

    def list(self) -> list[SyncRunDraft]:
        out: list[SyncRunDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_draft_store() -> SyncRunDraftStore:
    return MemorySyncRunDraftStore(items={}, order=[])


@dataclass
class CachedSyncRunDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunDraftStore
    entries: dict[str, SyncRunDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunDraft]:
        return self.inner.list()


def new_cached_sync_run_draft_store(inner: MemorySyncRunDraftStore, ttl: int, clock: Clock) -> SyncRunDraftStore:
    return CachedSyncRunDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunDraftQuery:
    """Selects sync run drafts. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunDraft]) -> list[SyncRunDraft]:
        matched: list[SyncRunDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_drafts(store: SyncRunDraftStore, query: SyncRunDraftQuery) -> list[SyncRunDraft]:
    return query.apply(store.list())


class SyncRunDraftStep(Protocol):
    """One step of the sync run draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunDraft, value: float) -> float: ...


@dataclass
class CapSyncRunDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSyncRunDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSyncRunDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SyncRunDraftEngine:
    """Runs the sync run draft steps in order and keeps a trace of each."""

    steps: list[SyncRunDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SyncRunDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_sync_run_draft_engine() -> SyncRunDraftEngine:
    return SyncRunDraftEngine(
        steps=[CapSyncRunDraftAdjuster(cap=34417.0), TieredSyncRunDraftAdjuster(bounds=[892.0, 4108.0, 6981.0, 7810.0], rates=[1.17, 1.17, 0.99, 1.15]), MinimumSyncRunDraftAdjuster(minimum=7.9)],
        trace=[],
        floor=3.5,
        ceiling=92802.9,
    )


@dataclass
class SyncRunDraftView:
    """How screens and exports show a sync run draft."""

    code: str
    label: str
    name_text: str
    column: str
    limit: str
    status_label: str


def to_sync_run_draft_view(item: SyncRunDraft) -> SyncRunDraftView:
    return SyncRunDraftView(
        code=item.code,
        label=truncate(item.label, 40),
        name_text=item.name,
        column=item.column,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_draft_views(items: list[SyncRunDraft]) -> list[SyncRunDraftView]:
    views: list[SyncRunDraftView] = []
    for item in items:
        views.append(to_sync_run_draft_view(item))
    return views


def sum_sync_run_draft_view(view: SyncRunDraftView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class SyncRunDraftManager:
    """Moves sync run drafts through their life cycle and keeps a journal of what it did."""

    store: SyncRunDraftStore
    validator: SyncRunDraftValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunDraftStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunDraftStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_sync_run_draft_manager(store: SyncRunDraftStore, clock: Clock) -> SyncRunDraftManager:
    return SyncRunDraftManager(
        store=store,
        validator=default_sync_run_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_draft_engine(),
    )


def normalize_sync_run_draft_code(code: str) -> str:
    """Puts a sync run draft code in its canonical SRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRD-"):
        return clean
    return f"SRD-{clean.replace(' ', '-')}"


def sync_run_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_connector_checkpoints_for_draft(items: list[ConnectorCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_sync_run_drafts_from_checkpoint(items: list[ConnectorCheckpoint]) -> list[SyncRunDraft]:
    out: list[SyncRunDraft] = []
    for item in items:
        derived = new_sync_run_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_sync_run_draft(item: SyncRunDraft) -> str:
    return normalize_connector_cycle_code(item.code)
