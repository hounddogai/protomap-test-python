"""Pending cursor windows: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_budget.mapping_audit import MappingAudit
from acme_data.domains.ingestion.mapping.mapping_budget.seasonal_mapping_budget import (
    normalize_seasonal_mapping_budget_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingCursorWindowStatus(StrEnum):
    """Where a pending cursor window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingCursorWindow:
    """One pending cursor window, with what the planners need to act on it."""

    code: str
    name: str
    threshold: float
    updated_at: int
    ceiling: float
    ends_at: int
    tags: list[str]
    revision: int
    status: PendingCursorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCursorWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingCursorWindowStatus) -> bool:
        match self.status:
            case PendingCursorWindowStatus.PROPOSED:
                match next_:
                    case PendingCursorWindowStatus.APPROVED:
                        return True
                return False
            case PendingCursorWindowStatus.APPROVED:
                return next_ == PendingCursorWindowStatus.REJECTED
            case PendingCursorWindowStatus.REJECTED:
                return next_ == PendingCursorWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingCursorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cursor window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.revision) * self.threshold, 2)

    def copy(self) -> PendingCursorWindow:
        return PendingCursorWindow(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            updated_at=self.updated_at,
            ceiling=self.ceiling,
            ends_at=self.ends_at,
            tags=self.tags,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_cursor_window(code: str, name: str) -> PendingCursorWindow:
    """Starts a pending cursor window in status proposed."""
    return PendingCursorWindow(
        code=code,
        name=name,
        threshold=0.0,
        updated_at=0,
        ceiling=0.0,
        ends_at=0,
        tags=[],
        revision=0,
        status=PendingCursorWindowStatus.PROPOSED,
    )


class PendingCursorWindowRule(Protocol):
    """A rule a pending cursor window must pass. Check returns its problems, or none."""

    def check(self, item: PendingCursorWindow) -> list[str]: ...


@dataclass
class PendingCursorWindowTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PendingCursorWindow) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PendingCursorWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: PendingCursorWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class PendingCursorWindowRequiredNameRule:
    message: str

    def check(self, item: PendingCursorWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCursorWindowValidator:
    """Runs every rule of a pending cursor window."""

    rules: list[PendingCursorWindowRule]

    def validate(self, item: PendingCursorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCursorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCursorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cursor_window_validator() -> PendingCursorWindowValidator:
    return PendingCursorWindowValidator(
        rules=[PendingCursorWindowTagsLimitRule(max_count=80, banned=["global", "lenient", "batched"]), PendingCursorWindowAllowedNameRule(allowed=["weighted"]), PendingCursorWindowRequiredNameRule(message="pending cursor window needs this field")],
    )


class PendingCursorWindowStore(Protocol):
    """Keeps pending cursor windows by code."""

    def find(self, code: str) -> PendingCursorWindow | None: ...

    def save(self, item: PendingCursorWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCursorWindow]: ...


@dataclass
class MemoryPendingCursorWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCursorWindow]
    order: list[str]

    def find(self, code: str) -> PendingCursorWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCursorWindow) -> None:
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

    def list(self) -> list[PendingCursorWindow]:
        out: list[PendingCursorWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cursor_window_store() -> PendingCursorWindowStore:
    return MemoryPendingCursorWindowStore(items={}, order=[])


@dataclass
class CachedPendingCursorWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCursorWindowStore
    entries: dict[str, PendingCursorWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCursorWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCursorWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCursorWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCursorWindow]:
        return self.inner.list()


def new_cached_pending_cursor_window_store(
    inner: MemoryPendingCursorWindowStore,
    ttl: int,
    clock: Clock,
) -> PendingCursorWindowStore:
    return CachedPendingCursorWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCursorWindowQuery:
    """Selects pending cursor windows. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCursorWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCursorWindow]) -> list[PendingCursorWindow]:
        matched: list[PendingCursorWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cursor_windows(
    store: PendingCursorWindowStore,
    query: PendingCursorWindowQuery,
) -> list[PendingCursorWindow]:
    return query.apply(store.list())


class PendingCursorWindowFactor(Protocol):
    """One step of the pending cursor window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCursorWindow, value: float) -> float: ...


@dataclass
class FlaggedPendingCursorWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingCursorWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingCursorWindowRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: PendingCursorWindow, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentPendingCursorWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingCursorWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingCursorWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCursorWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingCursorWindowEngine:
    """Runs the pending cursor window steps in order and keeps a trace of each."""

    steps: list[PendingCursorWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingCursorWindow) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingCursorWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_cursor_window_engine(flags: Registry) -> PendingCursorWindowEngine:
    return PendingCursorWindowEngine(
        steps=[FlaggedPendingCursorWindowAdjuster(flags=flags, flag="pending-cursor-window-legacy", percent=-1.4), PendingCursorWindowRevisionOffsetAdjuster(weight=0.87), PercentPendingCursorWindowAdjuster(percent=-18.4), TieredPendingCursorWindowAdjuster(bounds=[1818.0, 4991.0, 9535.0], rates=[0.83, 0.92, 0.89])],
        trace=[],
        floor=1.0,
        ceiling=52437.5,
    )


@dataclass
class PendingCursorWindowReport:
    """Totals of pending cursor windows by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_pending_cursor_window_report(
    title: str,
    items: list[PendingCursorWindow],
    clock: Clock,
) -> PendingCursorWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingCursorWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingCursorWindowManager:
    """Moves pending cursor windows through their life cycle and keeps a journal of what it did."""

    store: PendingCursorWindowStore
    validator: PendingCursorWindowValidator
    clock: Clock
    journal: list[str]
    engine: PendingCursorWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cursor window {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCursorWindowStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cursor window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCursorWindowStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cursor window {code} not found")
        result = self.engine.compute(item)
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


def new_pending_cursor_window_manager(
    store: PendingCursorWindowStore,
    clock: Clock,
    flags: Registry,
) -> PendingCursorWindowManager:
    return PendingCursorWindowManager(
        store=store,
        validator=default_pending_cursor_window_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_cursor_window_engine(flags),
    )


def pending_cursor_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_pending_cursor_window_code(code: str) -> str:
    """Puts a pending cursor window code in its canonical PCW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCW-"):
        return clean
    return f"PCW-{clean.replace(' ', '-')}"


def merge_pending_cursor_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_cursor_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_mapping_audits_for_window(items: list[MappingAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_pending_cursor_windows_from_audit(items: list[MappingAudit]) -> list[PendingCursorWindow]:
    out: list[PendingCursorWindow] = []
    for item in items:
        derived = new_pending_cursor_window(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_pending_cursor_window(item: PendingCursorWindow) -> str:
    return normalize_seasonal_mapping_budget_code(item.code)
