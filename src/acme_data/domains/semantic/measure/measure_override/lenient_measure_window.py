"""Lenient measure windows: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientMeasureWindowStatus(StrEnum):
    """Where a lenient measure window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientMeasureWindow:
    """The record of a lenient measure window and its current status."""

    code: str
    name: str
    owner_id: str
    budget: float
    archived: bool
    status: LenientMeasureWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMeasureWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientMeasureWindowStatus) -> bool:
        match self.status:
            case LenientMeasureWindowStatus.NEW:
                match next_:
                    case LenientMeasureWindowStatus.RUNNING | LenientMeasureWindowStatus.DONE:
                        return True
                return False
            case LenientMeasureWindowStatus.QUEUED:
                return next_ == LenientMeasureWindowStatus.RUNNING or next_ == LenientMeasureWindowStatus.FAILED
            case LenientMeasureWindowStatus.RUNNING:
                return next_ == LenientMeasureWindowStatus.DONE or next_ == LenientMeasureWindowStatus.FAILED
            case LenientMeasureWindowStatus.DONE:
                return next_ == LenientMeasureWindowStatus.FAILED
        return False

    def move_to(self, next_: LenientMeasureWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient measure window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> LenientMeasureWindow:
        return LenientMeasureWindow(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            budget=self.budget,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_measure_window(code: str, name: str) -> LenientMeasureWindow:
    """Starts a lenient measure window in status new."""
    return LenientMeasureWindow(
        code=code,
        name=name,
        owner_id="",
        budget=0.0,
        archived=False,
        status=LenientMeasureWindowStatus.NEW,
    )


class LenientMeasureWindowRule(Protocol):
    """A rule a lenient measure window must pass. Check returns its problems, or none."""

    def check(self, item: LenientMeasureWindow) -> list[str]: ...


@dataclass
class LenientMeasureWindowBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LenientMeasureWindow) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class LenientMeasureWindowOwnerIdLengthRule:
    max_length: int

    def check(self, item: LenientMeasureWindow) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureWindowRequiredNameRule:
    message: str

    def check(self, item: LenientMeasureWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureWindowNameLengthRule:
    max_length: int

    def check(self, item: LenientMeasureWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureWindowRequiredCodeRule:
    message: str

    def check(self, item: LenientMeasureWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureWindowValidator:
    """Runs every rule of a lenient measure window."""

    rules: list[LenientMeasureWindowRule]

    def validate(self, item: LenientMeasureWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientMeasureWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMeasureWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_measure_window_validator() -> LenientMeasureWindowValidator:
    return LenientMeasureWindowValidator(
        rules=[LenientMeasureWindowBudgetRangeRule(min=3.2, max=2954.5), LenientMeasureWindowOwnerIdLengthRule(max_length=3600), LenientMeasureWindowRequiredNameRule(message="lenient measure window needs an entry"), LenientMeasureWindowNameLengthRule(max_length=1000), LenientMeasureWindowRequiredCodeRule(message="lenient measure window needs an entry")],
    )


class LenientMeasureWindowStore(Protocol):
    """Keeps lenient measure windows by code."""

    def find(self, code: str) -> LenientMeasureWindow | None: ...

    def save(self, item: LenientMeasureWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMeasureWindow]: ...


@dataclass
class MemoryLenientMeasureWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMeasureWindow]
    order: list[str]

    def find(self, code: str) -> LenientMeasureWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMeasureWindow) -> None:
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

    def list(self) -> list[LenientMeasureWindow]:
        out: list[LenientMeasureWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_measure_window_store() -> LenientMeasureWindowStore:
    return MemoryLenientMeasureWindowStore(items={}, order=[])


@dataclass
class CachedLenientMeasureWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMeasureWindowStore
    entries: dict[str, LenientMeasureWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMeasureWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMeasureWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMeasureWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMeasureWindow]:
        return self.inner.list()


def new_cached_lenient_measure_window_store(
    inner: MemoryLenientMeasureWindowStore,
    ttl: int,
    clock: Clock,
) -> LenientMeasureWindowStore:
    return CachedLenientMeasureWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMeasureWindowQuery:
    """Selects lenient measure windows. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMeasureWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMeasureWindow]) -> list[LenientMeasureWindow]:
        matched: list[LenientMeasureWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_measure_windows(
    store: LenientMeasureWindowStore,
    query: LenientMeasureWindowQuery,
) -> list[LenientMeasureWindow]:
    return query.apply(store.list())


@dataclass
class LenientMeasureWindowView:
    """How screens and exports show a lenient measure window."""

    code: str
    name: str
    owner_id: str
    budget_text: str
    archived: str
    status_label: str


def to_lenient_measure_window_view(item: LenientMeasureWindow) -> LenientMeasureWindowView:
    return LenientMeasureWindowView(
        code=truncate(item.code, 120),
        name=item.name,
        owner_id=item.owner_id,
        budget_text=format(item.budget, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_measure_window_views(items: list[LenientMeasureWindow]) -> list[LenientMeasureWindowView]:
    views: list[LenientMeasureWindowView] = []
    for item in items:
        views.append(to_lenient_measure_window_view(item))
    return views


def sum_lenient_measure_window_view(view: LenientMeasureWindowView) -> float:
    parsed_budget = float(view.budget_text)
    return parsed_budget


@dataclass
class LenientMeasureWindowReport:
    """Totals of lenient measure windows by name."""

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


def build_lenient_measure_window_report(
    title: str,
    items: list[LenientMeasureWindow],
    clock: Clock,
) -> LenientMeasureWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientMeasureWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_lenient_measure_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_measure_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-measure-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_measure_window_code(code: str) -> str:
    """Puts a lenient measure window code in its canonical LMW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMW-"):
        return clean
    return f"LMW-{clean.replace(' ', '-')}"


def lenient_measure_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
