"""Tiered mapping drafts: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.slot.tiered_cursor_target import (
    TieredCursorTarget,
    classify_tiered_cursor_target,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredMappingDraftStatus(StrEnum):
    """Where a tiered mapping draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredMappingDraft:
    """A tiered mapping draft as the mapping team keeps it."""

    code: str
    title: str
    priority: int
    quantity: int
    window_days: int
    watermark: int
    retries: int
    status: TieredMappingDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMappingDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredMappingDraftStatus) -> bool:
        match self.status:
            case TieredMappingDraftStatus.IDLE:
                return next_ == TieredMappingDraftStatus.READY or next_ == TieredMappingDraftStatus.STOPPED
            case TieredMappingDraftStatus.WARMING:
                match next_:
                    case TieredMappingDraftStatus.STOPPED:
                        return True
                return False
            case TieredMappingDraftStatus.READY:
                match next_:
                    case TieredMappingDraftStatus.DRAINING | TieredMappingDraftStatus.STOPPED:
                        return True
                return False
            case TieredMappingDraftStatus.DRAINING:
                match next_:
                    case TieredMappingDraftStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredMappingDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered mapping draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered mapping draft'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.retries) - float(self.priority), 2)

    def copy(self) -> TieredMappingDraft:
        return TieredMappingDraft(
            code=self.code,
            title=self.title,
            priority=self.priority,
            quantity=self.quantity,
            window_days=self.window_days,
            watermark=self.watermark,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_mapping_draft(code: str, title: str) -> TieredMappingDraft:
    """Starts a tiered mapping draft in status idle."""
    return TieredMappingDraft(
        code=code,
        title=title,
        priority=0,
        quantity=0,
        window_days=0,
        watermark=0,
        retries=0,
        status=TieredMappingDraftStatus.IDLE,
    )


class TieredMappingDraftRule(Protocol):
    """A rule a tiered mapping draft must pass. Check returns its problems, or none."""

    def check(self, item: TieredMappingDraft) -> list[str]: ...


@dataclass
class TieredMappingDraftWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: TieredMappingDraft) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredMappingDraftPriorityRangeRule:
    min: int
    max: int

    def check(self, item: TieredMappingDraft) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class TieredMappingDraftRequiredCodeRule:
    message: str

    def check(self, item: TieredMappingDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMappingDraftValidator:
    """Runs every rule of a tiered mapping draft."""

    rules: list[TieredMappingDraftRule]

    def validate(self, item: TieredMappingDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredMappingDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMappingDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_mapping_draft_validator() -> TieredMappingDraftValidator:
    return TieredMappingDraftValidator(
        rules=[TieredMappingDraftWatermarkRangeRule(min=80, max=86400), TieredMappingDraftPriorityRangeRule(min=32, max=64), TieredMappingDraftRequiredCodeRule(message="tiered mapping draft needs a value")],
    )


class TieredMappingDraftStore(Protocol):
    """Keeps tiered mapping drafts by code."""

    def find(self, code: str) -> TieredMappingDraft | None: ...

    def save(self, item: TieredMappingDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMappingDraft]: ...


@dataclass
class MemoryTieredMappingDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMappingDraft]
    order: list[str]

    def find(self, code: str) -> TieredMappingDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMappingDraft) -> None:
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

    def list(self) -> list[TieredMappingDraft]:
        out: list[TieredMappingDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_mapping_draft_store() -> TieredMappingDraftStore:
    return MemoryTieredMappingDraftStore(items={}, order=[])


@dataclass
class CachedTieredMappingDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMappingDraftStore
    entries: dict[str, TieredMappingDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMappingDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMappingDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMappingDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMappingDraft]:
        return self.inner.list()


def new_cached_tiered_mapping_draft_store(
    inner: MemoryTieredMappingDraftStore,
    ttl: int,
    clock: Clock,
) -> TieredMappingDraftStore:
    return CachedTieredMappingDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMappingDraftQuery:
    """Selects tiered mapping drafts. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMappingDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMappingDraft]) -> list[TieredMappingDraft]:
        matched: list[TieredMappingDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_mapping_drafts(
    store: TieredMappingDraftStore,
    query: TieredMappingDraftQuery,
) -> list[TieredMappingDraft]:
    return query.apply(store.list())


class TieredMappingDraftModifier(Protocol):
    """One step of the tiered mapping draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMappingDraft, value: float) -> float: ...


@dataclass
class TieredTieredMappingDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredMappingDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumTieredMappingDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredMappingDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredMappingDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredMappingDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredMappingDraftPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: TieredMappingDraft, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentTieredMappingDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMappingDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMappingDraftEngine:
    """Runs the tiered mapping draft steps in order and keeps a trace of each."""

    steps: list[TieredMappingDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredMappingDraft) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredMappingDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_mapping_draft_engine() -> TieredMappingDraftEngine:
    return TieredMappingDraftEngine(
        steps=[TieredTieredMappingDraftAdjuster(bounds=[2591.0, 3338.0, 4579.0], rates=[1.09, 0.91, 1.06]), MinimumTieredMappingDraftAdjuster(minimum=24.8), CapTieredMappingDraftAdjuster(cap=40029.0), TieredMappingDraftPriorityOffsetAdjuster(weight=0.4), PercentTieredMappingDraftAdjuster(percent=8.6)],
        trace=[],
        floor=4.9,
        ceiling=99041.0,
    )


@dataclass
class TieredMappingDraftView:
    """How screens and exports show a tiered mapping draft."""

    code: str
    title_text: str
    priority: str
    quantity_text: str
    window_days: str
    watermark_text: str
    retries: str
    status_label: str


def to_tiered_mapping_draft_view(item: TieredMappingDraft) -> TieredMappingDraftView:
    return TieredMappingDraftView(
        code=item.code,
        title_text=truncate(item.title, 120),
        priority=str(item.priority),
        quantity_text=str(item.quantity),
        window_days=str(item.window_days),
        watermark_text=str(item.watermark),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_mapping_draft_views(items: list[TieredMappingDraft]) -> list[TieredMappingDraftView]:
    views: list[TieredMappingDraftView] = []
    for item in items:
        views.append(to_tiered_mapping_draft_view(item))
    return views


def sum_tiered_mapping_draft_view(view: TieredMappingDraftView) -> float:
    parsed_priority = int(view.priority)
    parsed_quantity = int(view.quantity_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_priority) + float(parsed_quantity) + float(parsed_window_days)


@dataclass
class TieredMappingDraftCoordinator:
    """Moves tiered mapping drafts through their life cycle and keeps a journal of what it did."""

    store: TieredMappingDraftStore
    validator: TieredMappingDraftValidator
    clock: Clock
    journal: list[str]
    engine: TieredMappingDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered mapping draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMappingDraftStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered mapping draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMappingDraftStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered mapping draft {code} not found")
        result = self.engine.compute(item)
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


def new_tiered_mapping_draft_coordinator(
    store: TieredMappingDraftStore,
    clock: Clock,
) -> TieredMappingDraftCoordinator:
    return TieredMappingDraftCoordinator(
        store=store,
        validator=default_tiered_mapping_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_mapping_draft_engine(),
    )


def tiered_mapping_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def tiered_mapping_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8419.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8419.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_mapping_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tiered_mapping_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-mapping-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_cursor_targets_for_draft(items: list[TieredCursorTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_tiered_mapping_drafts_from_target(items: list[TieredCursorTarget]) -> list[TieredMappingDraft]:
    out: list[TieredMappingDraft] = []
    for item in items:
        derived = new_tiered_mapping_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_tiered_mapping_draft(item: TieredMappingDraft) -> str:
    return classify_tiered_cursor_target(item.adjusted_load())
