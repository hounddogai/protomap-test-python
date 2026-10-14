"""Cursor targets: the record, its stores, calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.schedule.sync_run_override import (
    SyncRunOverride,
    sync_run_override_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CursorTargetStatus(StrEnum):
    """Where a cursor target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CursorTarget:
    """A cursor target. Its code is unique within a tenant."""

    code: str
    label: str
    accuracy: float
    weight: float
    batch_size: int
    phone: str
    tags: list[str]
    amount: float
    status: CursorTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CursorTargetStatus) -> bool:
        match self.status:
            case CursorTargetStatus.PLANNED:
                match next_:
                    case CursorTargetStatus.CANCELLED:
                        return True
                return False
            case CursorTargetStatus.SCHEDULED:
                match next_:
                    case CursorTargetStatus.IN_PROGRESS | CursorTargetStatus.COMPLETED:
                        return True
                return False
            case CursorTargetStatus.IN_PROGRESS:
                match next_:
                    case CursorTargetStatus.COMPLETED | CursorTargetStatus.CANCELLED:
                        return True
                return False
            case CursorTargetStatus.COMPLETED:
                return next_ == CursorTargetStatus.CANCELLED
        return False

    def move_to(self, next_: CursorTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(self.amount * self.accuracy, 2)

    def copy(self) -> CursorTarget:
        return CursorTarget(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            weight=self.weight,
            batch_size=self.batch_size,
            phone=self.phone,
            tags=self.tags,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cursor_target(code: str, label: str) -> CursorTarget:
    """Starts a cursor target in status planned."""
    return CursorTarget(
        code=code,
        label=label,
        accuracy=0.0,
        weight=0.0,
        batch_size=0,
        phone="",
        tags=[],
        amount=0.0,
        status=CursorTargetStatus.PLANNED,
    )


class CursorTargetStore(Protocol):
    """Keeps cursor targets by code."""

    def find(self, code: str) -> CursorTarget | None: ...

    def save(self, item: CursorTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorTarget]: ...


@dataclass
class MemoryCursorTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorTarget]
    order: list[str]

    def find(self, code: str) -> CursorTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorTarget) -> None:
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

    def list(self) -> list[CursorTarget]:
        out: list[CursorTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_target_store() -> CursorTargetStore:
    return MemoryCursorTargetStore(items={}, order=[])


@dataclass
class CachedCursorTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorTargetStore
    entries: dict[str, CursorTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorTarget]:
        return self.inner.list()


def new_cached_cursor_target_store(inner: MemoryCursorTargetStore, ttl: int, clock: Clock) -> CursorTargetStore:
    return CachedCursorTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorTargetQuery:
    """Selects cursor targets. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorTarget]) -> list[CursorTarget]:
        matched: list[CursorTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_targets(store: CursorTargetStore, query: CursorTargetQuery) -> list[CursorTarget]:
    return query.apply(store.list())


class CursorTargetAdjuster(Protocol):
    """One step of the cursor target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorTarget, value: float) -> float: ...


@dataclass
class FlaggedCursorTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCursorTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelCursorTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CursorTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCursorTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCursorTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorTargetAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: CursorTarget, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CursorTargetEngine:
    """Runs the cursor target steps in order and keeps a trace of each."""

    steps: list[CursorTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorTarget) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_target_engine(flags: Registry) -> CursorTargetEngine:
    return CursorTargetEngine(
        steps=[FlaggedCursorTargetAdjuster(flags=flags, flag="cursor-target-scheduled", percent=-1.0), RoundingCursorTargetAdjuster(step=5.0), LabelCursorTargetAdjuster(factors={"west": 0.87, "north": 0.94}), TieredCursorTargetAdjuster(bounds=[138.0, 1504.0, 1882.0, 3916.0], rates=[0.82, 1.07, 1.14, 0.94]), CapCursorTargetAdjuster(cap=46834.0), CursorTargetAmountOffsetAdjuster(weight=1.95)],
        trace=[],
        floor=1.1,
        ceiling=94289.5,
    )


@dataclass
class CursorTargetView:
    """How screens and exports show a cursor target."""

    code: str
    label_text: str
    accuracy_text: str
    weight_text: str
    batch_size_text: str
    phone: str
    amount: str
    status_label: str


def to_cursor_target_view(item: CursorTarget) -> CursorTargetView:
    return CursorTargetView(
        code=item.code,
        label_text=truncate(item.label, 40),
        accuracy_text=format(item.accuracy, ".2f"),
        weight_text=format(item.weight, ".2f"),
        batch_size_text=str(item.batch_size),
        phone=item.phone,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_target_views(items: list[CursorTarget]) -> list[CursorTargetView]:
    views: list[CursorTargetView] = []
    for item in items:
        views.append(to_cursor_target_view(item))
    return views


def sum_cursor_target_view(view: CursorTargetView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_weight = float(view.weight_text)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_accuracy + parsed_weight + float(parsed_batch_size)


def normalize_cursor_target_code(code: str) -> str:
    """Puts a cursor target code in its canonical CT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CT-"):
        return clean
    return f"CT-{clean.replace(' ', '-')}"


def probe_cursor_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_sync_run_overrides_for_target(items: list[SyncRunOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_cursor_targets_from_override(items: list[SyncRunOverride]) -> list[CursorTarget]:
    out: list[CursorTarget] = []
    for item in items:
        derived = new_cursor_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_cursor_target(item: CursorTarget) -> float:
    return sync_run_override_weight(7, True)
