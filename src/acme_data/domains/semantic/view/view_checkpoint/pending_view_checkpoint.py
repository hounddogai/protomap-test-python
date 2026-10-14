"""Pending view checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.strict_entry_notice.strict_cache_entry_profile import (
    StrictCacheEntryProfile,
    classify_strict_cache_entry_profile,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingViewCheckpointStatus(StrEnum):
    """Where a pending view checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingViewCheckpoint:
    """A pending view checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    updated_at: int
    ends_at: int
    pinned: bool
    name: str
    status: PendingViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingViewCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingViewCheckpointStatus) -> bool:
        match self.status:
            case PendingViewCheckpointStatus.DRAFT:
                match next_:
                    case PendingViewCheckpointStatus.PENDING | PendingViewCheckpointStatus.ACTIVE:
                        return True
                return False
            case PendingViewCheckpointStatus.PENDING:
                match next_:
                    case PendingViewCheckpointStatus.ACTIVE | PendingViewCheckpointStatus.CLOSED:
                        return True
                return False
            case PendingViewCheckpointStatus.ACTIVE:
                return next_ == PendingViewCheckpointStatus.SUSPENDED
            case PendingViewCheckpointStatus.SUSPENDED:
                return next_ == PendingViewCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: PendingViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.updated_at) * float(self.ends_at), 2)

    def copy(self) -> PendingViewCheckpoint:
        return PendingViewCheckpoint(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            pinned=self.pinned,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_view_checkpoint(code: str, label: str) -> PendingViewCheckpoint:
    """Starts a pending view checkpoint in status draft."""
    return PendingViewCheckpoint(
        code=code,
        label=label,
        updated_at=0,
        ends_at=0,
        pinned=False,
        name="",
        status=PendingViewCheckpointStatus.DRAFT,
    )


class PendingViewCheckpointRule(Protocol):
    """A rule a pending view checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PendingViewCheckpoint) -> list[str]: ...


@dataclass
class PendingViewCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: PendingViewCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingViewCheckpointRequiredNameRule:
    message: str

    def check(self, item: PendingViewCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingViewCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: PendingViewCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingViewCheckpointRequiredCodeRule:
    message: str

    def check(self, item: PendingViewCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingViewCheckpointPinnedGuardRule:
    limit: int

    def check(self, item: PendingViewCheckpoint) -> list[str]:
        if item.pinned and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PendingViewCheckpointValidator:
    """Runs every rule of a pending view checkpoint."""

    rules: list[PendingViewCheckpointRule]

    def validate(self, item: PendingViewCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingViewCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingViewCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_view_checkpoint_validator() -> PendingViewCheckpointValidator:
    return PendingViewCheckpointValidator(
        rules=[PendingViewCheckpointLabelLengthRule(max_length=16), PendingViewCheckpointRequiredNameRule(message="pending view checkpoint needs an entry"), PendingViewCheckpointCodePrefixRule(prefix="Q"), PendingViewCheckpointRequiredCodeRule(message="pending view checkpoint needs a value"), PendingViewCheckpointPinnedGuardRule(limit=86400)],
    )


class PendingViewCheckpointStore(Protocol):
    """Keeps pending view checkpoints by code."""

    def find(self, code: str) -> PendingViewCheckpoint | None: ...

    def save(self, item: PendingViewCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingViewCheckpoint]: ...


@dataclass
class MemoryPendingViewCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingViewCheckpoint]
    order: list[str]

    def find(self, code: str) -> PendingViewCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingViewCheckpoint) -> None:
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

    def list(self) -> list[PendingViewCheckpoint]:
        out: list[PendingViewCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_view_checkpoint_store() -> PendingViewCheckpointStore:
    return MemoryPendingViewCheckpointStore(items={}, order=[])


@dataclass
class CachedPendingViewCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingViewCheckpointStore
    entries: dict[str, PendingViewCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingViewCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingViewCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingViewCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingViewCheckpoint]:
        return self.inner.list()


def new_cached_pending_view_checkpoint_store(
    inner: MemoryPendingViewCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PendingViewCheckpointStore:
    return CachedPendingViewCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingViewCheckpointQuery:
    """Selects pending view checkpoints. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingViewCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingViewCheckpoint]) -> list[PendingViewCheckpoint]:
        matched: list[PendingViewCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_view_checkpoints(
    store: PendingViewCheckpointStore,
    query: PendingViewCheckpointQuery,
) -> list[PendingViewCheckpoint]:
    return query.apply(store.list())


class PendingViewCheckpointFactor(Protocol):
    """One step of the pending view checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingViewCheckpoint, value: float) -> float: ...


@dataclass
class PendingViewCheckpointUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: PendingViewCheckpoint, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class LabelPendingViewCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingViewCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingViewCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingViewCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingViewCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingViewCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingViewCheckpointEngine:
    """Runs the pending view checkpoint steps in order and keeps a trace of each."""

    steps: list[PendingViewCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingViewCheckpoint) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingViewCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_view_checkpoint_engine() -> PendingViewCheckpointEngine:
    return PendingViewCheckpointEngine(
        steps=[PendingViewCheckpointUpdatedAtOffsetAdjuster(weight=0.4), LabelPendingViewCheckpointAdjuster(factors={"west": 0.75}), PercentPendingViewCheckpointAdjuster(percent=5.3), CapPendingViewCheckpointAdjuster(cap=30422.0)],
        trace=[],
        floor=4.3,
        ceiling=46344.1,
    )


@dataclass
class PendingViewCheckpointView:
    """How screens and exports show a pending view checkpoint."""

    code: str
    label: str
    updated_at: str
    ends_at: str
    pinned: str
    name: str
    status_label: str


def to_pending_view_checkpoint_view(item: PendingViewCheckpoint) -> PendingViewCheckpointView:
    return PendingViewCheckpointView(
        code=item.code,
        label=item.label,
        updated_at=str(item.updated_at),
        ends_at=str(item.ends_at),
        pinned=f"{item.pinned}",
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_pending_view_checkpoint_views(items: list[PendingViewCheckpoint]) -> list[PendingViewCheckpointView]:
    views: list[PendingViewCheckpointView] = []
    for item in items:
        views.append(to_pending_view_checkpoint_view(item))
    return views


def sum_pending_view_checkpoint_view(view: PendingViewCheckpointView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_updated_at) + float(parsed_ends_at)


@dataclass
class PendingViewCheckpointReport:
    """Totals of pending view checkpoints by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_pending_view_checkpoint_report(
    title: str,
    items: list[PendingViewCheckpoint],
    clock: Clock,
) -> PendingViewCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PendingViewCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingViewCheckpointWorkflow:
    """Moves pending view checkpoints through their life cycle and keeps a journal of what it did."""

    store: PendingViewCheckpointStore
    validator: PendingViewCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: PendingViewCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending view checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingViewCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending view checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingViewCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending view checkpoint {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_view_checkpoint_workflow(
    store: PendingViewCheckpointStore,
    clock: Clock,
) -> PendingViewCheckpointWorkflow:
    return PendingViewCheckpointWorkflow(
        store=store,
        validator=default_pending_view_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_view_checkpoint_engine(),
    )


def pending_view_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_view_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_strict_cache_entry_profiles_for_checkpoint(items: list[StrictCacheEntryProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_pending_view_checkpoints_from_profile(
    items: list[StrictCacheEntryProfile],
) -> list[PendingViewCheckpoint]:
    out: list[PendingViewCheckpoint] = []
    for item in items:
        derived = new_pending_view_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_pending_view_checkpoint(item: PendingViewCheckpoint) -> str:
    return classify_strict_cache_entry_profile(item.adjusted_exposure())
