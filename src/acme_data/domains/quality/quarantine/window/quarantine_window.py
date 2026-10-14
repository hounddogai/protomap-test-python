"""Quarantine windows: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.item.global_rule_set_threshold import GlobalRuleSetThreshold
from acme_data.domains.quality.rule_set.item.seasonal_rule_set_item import seasonal_rule_set_item_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QuarantineWindowStatus(StrEnum):
    """Where a quarantine window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineWindow:
    """One quarantine window, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    capacity: int
    limit: int
    source: str
    notes: str
    title: str
    partition: str
    unit: str
    updated_at: int
    status: QuarantineWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineWindowStatus) -> bool:
        match self.status:
            case QuarantineWindowStatus.PLANNED:
                return next_ == QuarantineWindowStatus.IN_PROGRESS
            case QuarantineWindowStatus.SCHEDULED:
                match next_:
                    case QuarantineWindowStatus.IN_PROGRESS | QuarantineWindowStatus.CANCELLED:
                        return True
                return False
            case QuarantineWindowStatus.IN_PROGRESS:
                return next_ == QuarantineWindowStatus.COMPLETED or next_ == QuarantineWindowStatus.CANCELLED
            case QuarantineWindowStatus.COMPLETED:
                match next_:
                    case QuarantineWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'quarantine window'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.limit) * float(self.capacity), 2)

    def copy(self) -> QuarantineWindow:
        return QuarantineWindow(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            capacity=self.capacity,
            limit=self.limit,
            source=self.source,
            notes=self.notes,
            title=self.title,
            partition=self.partition,
            unit=self.unit,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_quarantine_window(code: str, name: str) -> QuarantineWindow:
    """Starts a quarantine window in status planned."""
    return QuarantineWindow(
        code=code,
        name=name,
        sequence=0,
        capacity=0,
        limit=0,
        source="",
        notes="",
        title="",
        partition="",
        unit="",
        updated_at=0,
        status=QuarantineWindowStatus.PLANNED,
    )


class QuarantineWindowRule(Protocol):
    """A rule a quarantine window must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineWindow) -> list[str]: ...


@dataclass
class QuarantineWindowRequiredNameRule:
    message: str

    def check(self, item: QuarantineWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineWindowRequiredSourceRule:
    message: str

    def check(self, item: QuarantineWindow) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineWindowCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineWindowValidator:
    """Runs every rule of a quarantine window."""

    rules: list[QuarantineWindowRule]

    def validate(self, item: QuarantineWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_window_validator() -> QuarantineWindowValidator:
    return QuarantineWindowValidator(
        rules=[QuarantineWindowRequiredNameRule(message="quarantine window needs this field"), QuarantineWindowRequiredSourceRule(message="quarantine window needs this field"), QuarantineWindowCodePrefixRule(prefix="OPS")],
    )


class QuarantineWindowStore(Protocol):
    """Keeps quarantine windows by code."""

    def find(self, code: str) -> QuarantineWindow | None: ...

    def save(self, item: QuarantineWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineWindow]: ...


@dataclass
class MemoryQuarantineWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineWindow]
    order: list[str]

    def find(self, code: str) -> QuarantineWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineWindow) -> None:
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

    def list(self) -> list[QuarantineWindow]:
        out: list[QuarantineWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_window_store() -> QuarantineWindowStore:
    return MemoryQuarantineWindowStore(items={}, order=[])


@dataclass
class CachedQuarantineWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineWindowStore
    entries: dict[str, QuarantineWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineWindow]:
        return self.inner.list()


def new_cached_quarantine_window_store(
    inner: MemoryQuarantineWindowStore,
    ttl: int,
    clock: Clock,
) -> QuarantineWindowStore:
    return CachedQuarantineWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineWindowQuery:
    """Selects quarantine windows. Empty fields match all."""

    source: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineWindow]) -> list[QuarantineWindow]:
        matched: list[QuarantineWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_windows(store: QuarantineWindowStore, query: QuarantineWindowQuery) -> list[QuarantineWindow]:
    return query.apply(store.list())


class QuarantineWindowStep(Protocol):
    """One step of the quarantine window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineWindow, value: float) -> float: ...


@dataclass
class RoundingQuarantineWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumQuarantineWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedQuarantineWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineWindowEngine:
    """Runs the quarantine window steps in order and keeps a trace of each."""

    steps: list[QuarantineWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineWindow) -> float:
        current = item.adjusted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_window_engine(flags: Registry) -> QuarantineWindowEngine:
    return QuarantineWindowEngine(
        steps=[RoundingQuarantineWindowAdjuster(step=5.0), MinimumQuarantineWindowAdjuster(minimum=35.8), FlaggedQuarantineWindowAdjuster(flags=flags, flag="quarantine-window-tiered", percent=4.9)],
        trace=[],
        floor=2.0,
        ceiling=98097.8,
    )


@dataclass
class QuarantineWindowView:
    """How screens and exports show a quarantine window."""

    code_text: str
    name_text: str
    sequence: str
    capacity: str
    limit_text: str
    source_text: str
    notes: str
    title: str
    partition: str
    unit: str
    updated_at: str
    status_label: str


def to_quarantine_window_view(item: QuarantineWindow) -> QuarantineWindowView:
    return QuarantineWindowView(
        code_text=item.code,
        name_text=truncate(item.name, 80),
        sequence=str(item.sequence),
        capacity=str(item.capacity),
        limit_text=str(item.limit),
        source_text=truncate(item.source, 40),
        notes=item.notes,
        title=item.title,
        partition=item.partition,
        unit=truncate(item.unit, 80),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_window_views(items: list[QuarantineWindow]) -> list[QuarantineWindowView]:
    views: list[QuarantineWindowView] = []
    for item in items:
        views.append(to_quarantine_window_view(item))
    return views


def sum_quarantine_window_view(view: QuarantineWindowView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_capacity = int(view.capacity)
    parsed_limit = int(view.limit_text)
    return float(parsed_sequence) + float(parsed_capacity) + float(parsed_limit)


@dataclass
class QuarantineWindowCoordinator:
    """Moves quarantine windows through their life cycle and keeps a journal of what it did."""

    store: QuarantineWindowStore
    validator: QuarantineWindowValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine window {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine window {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_quarantine_window_coordinator(
    store: QuarantineWindowStore,
    clock: Clock,
    flags: Registry,
) -> QuarantineWindowCoordinator:
    return QuarantineWindowCoordinator(
        store=store,
        validator=default_quarantine_window_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_window_engine(flags),
    )


def merge_quarantine_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def quarantine_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_global_rule_set_thresholds_for_window(items: list[GlobalRuleSetThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_quarantine_windows_from_threshold(items: list[GlobalRuleSetThreshold]) -> list[QuarantineWindow]:
    out: list[QuarantineWindow] = []
    for item in items:
        derived = new_quarantine_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_quarantine_window(item: QuarantineWindow) -> str:
    return seasonal_rule_set_item_bucket(item.adjusted_total())
