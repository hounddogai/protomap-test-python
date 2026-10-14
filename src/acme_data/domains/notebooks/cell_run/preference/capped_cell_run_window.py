"""Capped cell run windows: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.snapshot_window.pending_snapshot_budget import (
    PendingSnapshotBudget,
    pending_snapshot_budget_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCellRunWindowStatus(StrEnum):
    """Where a capped cell run window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedCellRunWindow:
    """A capped cell run window. Its code is unique within a tenant."""

    code: str
    title: str
    description: str
    version: int
    tags: list[str]
    limit: int
    threshold: float
    name: str
    status: CappedCellRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCellRunWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedCellRunWindowStatus) -> bool:
        match self.status:
            case CappedCellRunWindowStatus.DRAFT:
                return next_ == CappedCellRunWindowStatus.PENDING
            case CappedCellRunWindowStatus.PENDING:
                match next_:
                    case CappedCellRunWindowStatus.ACTIVE:
                        return True
                return False
            case CappedCellRunWindowStatus.ACTIVE:
                return next_ == CappedCellRunWindowStatus.SUSPENDED or next_ == CappedCellRunWindowStatus.CLOSED
            case CappedCellRunWindowStatus.SUSPENDED:
                match next_:
                    case CappedCellRunWindowStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCellRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cell run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.version) * self.threshold, 2)

    def copy(self) -> CappedCellRunWindow:
        return CappedCellRunWindow(
            code=self.code,
            title=self.title,
            description=self.description,
            version=self.version,
            tags=self.tags,
            limit=self.limit,
            threshold=self.threshold,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_cell_run_window(code: str, title: str) -> CappedCellRunWindow:
    """Starts a capped cell run window in status draft."""
    return CappedCellRunWindow(
        code=code,
        title=title,
        description="",
        version=0,
        tags=[],
        limit=0,
        threshold=0.0,
        name="",
        status=CappedCellRunWindowStatus.DRAFT,
    )


class CappedCellRunWindowRule(Protocol):
    """A rule a capped cell run window must pass. Check returns its problems, or none."""

    def check(self, item: CappedCellRunWindow) -> list[str]: ...


@dataclass
class CappedCellRunWindowRequiredDescriptionRule:
    message: str

    def check(self, item: CappedCellRunWindow) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunWindowDescriptionLengthRule:
    max_length: int

    def check(self, item: CappedCellRunWindow) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCellRunWindowLimitRangeRule:
    min: int
    max: int

    def check(self, item: CappedCellRunWindow) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class CappedCellRunWindowValidator:
    """Runs every rule of a capped cell run window."""

    rules: list[CappedCellRunWindowRule]

    def validate(self, item: CappedCellRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCellRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCellRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cell_run_window_validator() -> CappedCellRunWindowValidator:
    return CappedCellRunWindowValidator(
        rules=[CappedCellRunWindowRequiredDescriptionRule(message="capped cell run window needs this field"), CappedCellRunWindowDescriptionLengthRule(max_length=3600), CappedCellRunWindowLimitRangeRule(min=64, max=255)],
    )


class CappedCellRunWindowStore(Protocol):
    """Keeps capped cell run windows by code."""

    def find(self, code: str) -> CappedCellRunWindow | None: ...

    def save(self, item: CappedCellRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCellRunWindow]: ...


@dataclass
class MemoryCappedCellRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCellRunWindow]
    order: list[str]

    def find(self, code: str) -> CappedCellRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCellRunWindow) -> None:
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

    def list(self) -> list[CappedCellRunWindow]:
        out: list[CappedCellRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cell_run_window_store() -> CappedCellRunWindowStore:
    return MemoryCappedCellRunWindowStore(items={}, order=[])


@dataclass
class CachedCappedCellRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCellRunWindowStore
    entries: dict[str, CappedCellRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCellRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCellRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCellRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCellRunWindow]:
        return self.inner.list()


def new_cached_capped_cell_run_window_store(
    inner: MemoryCappedCellRunWindowStore,
    ttl: int,
    clock: Clock,
) -> CappedCellRunWindowStore:
    return CachedCappedCellRunWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCellRunWindowQuery:
    """Selects capped cell run windows. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCellRunWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCellRunWindow]) -> list[CappedCellRunWindow]:
        matched: list[CappedCellRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cell_run_windows(
    store: CappedCellRunWindowStore,
    query: CappedCellRunWindowQuery,
) -> list[CappedCellRunWindow]:
    return query.apply(store.list())


class CappedCellRunWindowFactor(Protocol):
    """One step of the capped cell run window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCellRunWindow, value: float) -> float: ...


@dataclass
class TitleCappedCellRunWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedCellRunWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedCellRunWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCellRunWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCappedCellRunWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCellRunWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedCellRunWindowVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: CappedCellRunWindow, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CapCappedCellRunWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCellRunWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedCellRunWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCellRunWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedCellRunWindowEngine:
    """Runs the capped cell run window steps in order and keeps a trace of each."""

    steps: list[CappedCellRunWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedCellRunWindow) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[CappedCellRunWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_cell_run_window_engine(flags: Registry) -> CappedCellRunWindowEngine:
    return CappedCellRunWindowEngine(
        steps=[TitleCappedCellRunWindowAdjuster(factors={"east": 1.13, "north": 1.04, "west": 0.91}), MinimumCappedCellRunWindowAdjuster(minimum=10.6), RoundingCappedCellRunWindowAdjuster(step=0.5), CappedCellRunWindowVersionOffsetAdjuster(weight=0.68), CapCappedCellRunWindowAdjuster(cap=47838.0), FlaggedCappedCellRunWindowAdjuster(flags=flags, flag="capped-cell-run-window-tiered", percent=-8.9)],
        trace=[],
        floor=3.3,
        ceiling=97768.4,
    )


@dataclass
class CappedCellRunWindowReport:
    """Totals of capped cell run windows by title."""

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


def build_capped_cell_run_window_report(
    title: str,
    items: list[CappedCellRunWindow],
    clock: Clock,
) -> CappedCellRunWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedCellRunWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_capped_cell_run_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_capped_cell_run_window_code(code: str) -> str:
    """Puts a capped cell run window code in its canonical CCRW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCRW-"):
        return clean
    return f"CCRW-{clean.replace(' ', '-')}"


def capped_cell_run_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_cell_run_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_pending_snapshot_budgets_for_window(items: list[PendingSnapshotBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_capped_cell_run_windows_from_budget(items: list[PendingSnapshotBudget]) -> list[CappedCellRunWindow]:
    out: list[CappedCellRunWindow] = []
    for item in items:
        derived = new_capped_cell_run_window(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_capped_cell_run_window(item: CappedCellRunWindow) -> float:
    return pending_snapshot_budget_weight(7, True)
