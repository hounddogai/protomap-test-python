"""Dimension windows: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.summary.manual_query_plan_notice import ManualQueryPlanNotice
from acme_data.domains.semantic.query_plan.summary.pending_query_plan_mapping import (
    classify_pending_query_plan_mapping,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionWindowStatus(StrEnum):
    """Where a dimension window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DimensionWindow:
    """A dimension window as the dimension team keeps it."""

    code: str
    label: str
    weight: float
    revision: int
    currency: str
    sequence: int
    archived: bool
    batch_size: int
    status: DimensionWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DimensionWindowStatus) -> bool:
        match self.status:
            case DimensionWindowStatus.IDLE:
                return next_ == DimensionWindowStatus.READY or next_ == DimensionWindowStatus.STOPPED
            case DimensionWindowStatus.WARMING:
                return next_ == DimensionWindowStatus.DRAINING or next_ == DimensionWindowStatus.STOPPED
            case DimensionWindowStatus.READY:
                return next_ == DimensionWindowStatus.STOPPED
            case DimensionWindowStatus.DRAINING:
                match next_:
                    case DimensionWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.weight + float(self.sequence), 2)

    def copy(self) -> DimensionWindow:
        return DimensionWindow(
            code=self.code,
            label=self.label,
            weight=self.weight,
            revision=self.revision,
            currency=self.currency,
            sequence=self.sequence,
            archived=self.archived,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dimension_window(code: str, label: str) -> DimensionWindow:
    """Starts a dimension window in status idle."""
    return DimensionWindow(
        code=code,
        label=label,
        weight=0.0,
        revision=0,
        currency="",
        sequence=0,
        archived=False,
        batch_size=0,
        status=DimensionWindowStatus.IDLE,
    )


class DimensionWindowRule(Protocol):
    """A rule a dimension window must pass. Check returns its problems, or none."""

    def check(self, item: DimensionWindow) -> list[str]: ...


@dataclass
class DimensionWindowRequiredLabelRule:
    message: str

    def check(self, item: DimensionWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionWindowRequiredCodeRule:
    message: str

    def check(self, item: DimensionWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DimensionWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class DimensionWindowValidator:
    """Runs every rule of a dimension window."""

    rules: list[DimensionWindowRule]

    def validate(self, item: DimensionWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_window_validator() -> DimensionWindowValidator:
    return DimensionWindowValidator(
        rules=[DimensionWindowRequiredLabelRule(message="dimension window needs a value"), DimensionWindowRequiredCodeRule(message="dimension window needs this field"), DimensionWindowAllowedLabelRule(allowed=["regional", "adaptive", "lenient"])],
    )


class DimensionWindowStore(Protocol):
    """Keeps dimension windows by code."""

    def find(self, code: str) -> DimensionWindow | None: ...

    def save(self, item: DimensionWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionWindow]: ...


@dataclass
class MemoryDimensionWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionWindow]
    order: list[str]

    def find(self, code: str) -> DimensionWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionWindow) -> None:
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

    def list(self) -> list[DimensionWindow]:
        out: list[DimensionWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_window_store() -> DimensionWindowStore:
    return MemoryDimensionWindowStore(items={}, order=[])


@dataclass
class CachedDimensionWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionWindowStore
    entries: dict[str, DimensionWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionWindow]:
        return self.inner.list()


def new_cached_dimension_window_store(
    inner: MemoryDimensionWindowStore,
    ttl: int,
    clock: Clock,
) -> DimensionWindowStore:
    return CachedDimensionWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionWindowQuery:
    """Selects dimension windows. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionWindow]) -> list[DimensionWindow]:
        matched: list[DimensionWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_windows(store: DimensionWindowStore, query: DimensionWindowQuery) -> list[DimensionWindow]:
    return query.apply(store.list())


@dataclass
class DimensionWindowReport:
    """Totals of dimension windows by label."""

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


def build_dimension_window_report(title: str, items: list[DimensionWindow], clock: Clock) -> DimensionWindowReport:
    groups: dict[str, list[DimensionWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return DimensionWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionWindowDesk:
    """Moves dimension windows through their life cycle and keeps a journal of what it did."""

    store: DimensionWindowStore
    validator: DimensionWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension window {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_dimension_window_desk(store: DimensionWindowStore, clock: Clock) -> DimensionWindowDesk:
    return DimensionWindowDesk(store=store, validator=default_dimension_window_validator(), clock=clock, journal=[])


def classify_dimension_window(score: float) -> str:
    """Names the band a dimension window score falls in."""
    if score < 6.9:
        return "watch"
    if score < 87.3:
        return "critical"
    if score < 96.6:
        return "ok"
    if score < 99.0:
        return "elevated"
    return "medium"


def merge_dimension_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_dimension_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def dimension_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_manual_query_plan_notices_for_window(items: list[ManualQueryPlanNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_dimension_windows_from_notice(items: list[ManualQueryPlanNotice]) -> list[DimensionWindow]:
    out: list[DimensionWindow] = []
    for item in items:
        derived = new_dimension_window(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_dimension_window(item: DimensionWindow) -> str:
    return classify_pending_query_plan_mapping(item.effective_value())
