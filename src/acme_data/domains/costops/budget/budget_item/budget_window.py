"""Budget windows: the record, its validation rules, stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.exception.budget_baseline import BudgetBaseline
from acme_data.domains.costops.budget.exception.strict_budget_rollup import normalize_strict_budget_rollup_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetWindowStatus(StrEnum):
    """Where a budget window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BudgetWindow:
    """One budget window, with what the planners need to act on it."""

    code: str
    name: str
    timezone: str
    visible: bool
    job_id: str
    amount: float
    status: BudgetWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetWindowStatus) -> bool:
        match self.status:
            case BudgetWindowStatus.CREATED:
                match next_:
                    case BudgetWindowStatus.VALIDATED | BudgetWindowStatus.PUBLISHED:
                        return True
                return False
            case BudgetWindowStatus.VALIDATED:
                return next_ == BudgetWindowStatus.RETIRED
            case BudgetWindowStatus.PUBLISHED:
                match next_:
                    case BudgetWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> BudgetWindow:
        return BudgetWindow(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            visible=self.visible,
            job_id=self.job_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_window(code: str, name: str) -> BudgetWindow:
    """Starts a budget window in status created."""
    return BudgetWindow(
        code=code,
        name=name,
        timezone="",
        visible=False,
        job_id="",
        amount=0.0,
        status=BudgetWindowStatus.CREATED,
    )


class BudgetWindowRule(Protocol):
    """A rule a budget window must pass. Check returns its problems, or none."""

    def check(self, item: BudgetWindow) -> list[str]: ...


@dataclass
class BudgetWindowCodeLengthRule:
    max_length: int

    def check(self, item: BudgetWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetWindowRequiredNameRule:
    message: str

    def check(self, item: BudgetWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: BudgetWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class BudgetWindowVisibleGuardRule:
    limit: float

    def check(self, item: BudgetWindow) -> list[str]:
        if item.visible and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while visible"]
        return []


@dataclass
class BudgetWindowValidator:
    """Runs every rule of a budget window."""

    rules: list[BudgetWindowRule]

    def validate(self, item: BudgetWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_window_validator() -> BudgetWindowValidator:
    return BudgetWindowValidator(
        rules=[BudgetWindowCodeLengthRule(max_length=16), BudgetWindowRequiredNameRule(message="budget window needs an entry"), BudgetWindowAllowedNameRule(allowed=["adaptive", "seasonal"]), BudgetWindowVisibleGuardRule(limit=1.1)],
    )


class BudgetWindowStore(Protocol):
    """Keeps budget windows by code."""

    def find(self, code: str) -> BudgetWindow | None: ...

    def save(self, item: BudgetWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetWindow]: ...


@dataclass
class MemoryBudgetWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetWindow]
    order: list[str]

    def find(self, code: str) -> BudgetWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetWindow) -> None:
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

    def list(self) -> list[BudgetWindow]:
        out: list[BudgetWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_window_store() -> BudgetWindowStore:
    return MemoryBudgetWindowStore(items={}, order=[])


@dataclass
class CachedBudgetWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetWindowStore
    entries: dict[str, BudgetWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetWindow]:
        return self.inner.list()


def new_cached_budget_window_store(inner: MemoryBudgetWindowStore, ttl: int, clock: Clock) -> BudgetWindowStore:
    return CachedBudgetWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetWindowQuery:
    """Selects budget windows. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetWindow]) -> list[BudgetWindow]:
        matched: list[BudgetWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_windows(store: BudgetWindowStore, query: BudgetWindowQuery) -> list[BudgetWindow]:
    return query.apply(store.list())


@dataclass
class BudgetWindowReport:
    """Totals of budget windows by name."""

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


def build_budget_window_report(title: str, items: list[BudgetWindow], clock: Clock) -> BudgetWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BudgetWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_budget_window(score: float) -> str:
    """Names the band a budget window score falls in."""
    if score < 9.0:
        return "watch"
    if score < 37.1:
        return "minimal"
    if score < 43.2:
        return "low"
    return "critical"


def normalize_budget_window_code(code: str) -> str:
    """Puts a budget window code in its canonical BW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BW-"):
        return clean
    return f"BW-{clean.replace(' ', '-')}"


def summarize_budget_baselines_for_window(items: list[BudgetBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_budget_windows_from_baseline(items: list[BudgetBaseline]) -> list[BudgetWindow]:
    out: list[BudgetWindow] = []
    for item in items:
        derived = new_budget_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_budget_window(item: BudgetWindow) -> str:
    return normalize_strict_budget_rollup_code(item.code)
