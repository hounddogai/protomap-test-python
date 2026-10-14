"""Budget rollups: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetRollupStatus(StrEnum):
    """Where a budget rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BudgetRollup:
    """A budget rollup. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    currency: str
    name: str
    status: BudgetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BudgetRollupStatus) -> bool:
        match self.status:
            case BudgetRollupStatus.DRAFT:
                match next_:
                    case BudgetRollupStatus.SUSPENDED:
                        return True
                return False
            case BudgetRollupStatus.PENDING:
                return next_ == BudgetRollupStatus.SUSPENDED or next_ == BudgetRollupStatus.CLOSED
            case BudgetRollupStatus.ACTIVE:
                match next_:
                    case BudgetRollupStatus.SUSPENDED | BudgetRollupStatus.CLOSED:
                        return True
                return False
            case BudgetRollupStatus.SUSPENDED:
                return next_ == BudgetRollupStatus.CLOSED
        return False

    def move_to(self, next_: BudgetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> BudgetRollup:
        return BudgetRollup(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            currency=self.currency,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_budget_rollup(code: str, label: str) -> BudgetRollup:
    """Starts a budget rollup in status draft."""
    return BudgetRollup(
        code=code,
        label=label,
        bytes_scanned=0,
        currency="",
        name="",
        status=BudgetRollupStatus.DRAFT,
    )


class BudgetRollupRule(Protocol):
    """A rule a budget rollup must pass. Check returns its problems, or none."""

    def check(self, item: BudgetRollup) -> list[str]: ...


@dataclass
class BudgetRollupLabelLengthRule:
    max_length: int

    def check(self, item: BudgetRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetRollupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: BudgetRollup) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetRollupCurrencyLengthRule:
    max_length: int

    def check(self, item: BudgetRollup) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetRollupRequiredCurrencyRule:
    message: str

    def check(self, item: BudgetRollup) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetRollupValidator:
    """Runs every rule of a budget rollup."""

    rules: list[BudgetRollupRule]

    def validate(self, item: BudgetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_rollup_validator() -> BudgetRollupValidator:
    return BudgetRollupValidator(
        rules=[BudgetRollupLabelLengthRule(max_length=86400), BudgetRollupBytesScannedRangeRule(min=120, max=120), BudgetRollupCurrencyLengthRule(max_length=64), BudgetRollupRequiredCurrencyRule(message="budget rollup needs this field")],
    )


class BudgetRollupStore(Protocol):
    """Keeps budget rollups by code."""

    def find(self, code: str) -> BudgetRollup | None: ...

    def save(self, item: BudgetRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetRollup]: ...


@dataclass
class MemoryBudgetRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetRollup]
    order: list[str]

    def find(self, code: str) -> BudgetRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetRollup) -> None:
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

    def list(self) -> list[BudgetRollup]:
        out: list[BudgetRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_rollup_store() -> BudgetRollupStore:
    return MemoryBudgetRollupStore(items={}, order=[])


@dataclass
class CachedBudgetRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetRollupStore
    entries: dict[str, BudgetRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetRollup]:
        return self.inner.list()


def new_cached_budget_rollup_store(inner: MemoryBudgetRollupStore, ttl: int, clock: Clock) -> BudgetRollupStore:
    return CachedBudgetRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetRollupQuery:
    """Selects budget rollups. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetRollup]) -> list[BudgetRollup]:
        matched: list[BudgetRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_rollups(store: BudgetRollupStore, query: BudgetRollupQuery) -> list[BudgetRollup]:
    return query.apply(store.list())


class BudgetRollupStep(Protocol):
    """One step of the budget rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetRollup, value: float) -> float: ...


@dataclass
class BudgetRollupBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: BudgetRollup, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class FlaggedBudgetRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBudgetRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBudgetRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BudgetRollupEngine:
    """Runs the budget rollup steps in order and keeps a trace of each."""

    steps: list[BudgetRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetRollup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_rollup_engine(flags: Registry) -> BudgetRollupEngine:
    return BudgetRollupEngine(
        steps=[BudgetRollupBytesScannedOffsetAdjuster(weight=1.37), FlaggedBudgetRollupAdjuster(flags=flags, flag="budget-rollup-legacy", percent=-3.3), PercentBudgetRollupAdjuster(percent=-24.2), RoundingBudgetRollupAdjuster(step=0.5)],
        trace=[],
        floor=0.9,
        ceiling=43818.2,
    )


@dataclass
class BudgetRollupView:
    """How screens and exports show a budget rollup."""

    code: str
    label_text: str
    bytes_scanned: str
    currency: str
    name: str
    status_label: str


def to_budget_rollup_view(item: BudgetRollup) -> BudgetRollupView:
    return BudgetRollupView(
        code=item.code,
        label_text=truncate(item.label, 40),
        bytes_scanned=str(item.bytes_scanned),
        currency=item.currency,
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_budget_rollup_views(items: list[BudgetRollup]) -> list[BudgetRollupView]:
    views: list[BudgetRollupView] = []
    for item in items:
        views.append(to_budget_rollup_view(item))
    return views


def sum_budget_rollup_view(view: BudgetRollupView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class BudgetRollupReport:
    """Totals of budget rollups by label."""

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


def build_budget_rollup_report(title: str, items: list[BudgetRollup], clock: Clock) -> BudgetRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BudgetRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BudgetRollupManager:
    """Moves budget rollups through their life cycle and keeps a journal of what it did."""

    store: BudgetRollupStore
    validator: BudgetRollupValidator
    clock: Clock
    journal: list[str]
    engine: BudgetRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget rollup {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_budget_rollup_manager(store: BudgetRollupStore, clock: Clock, flags: Registry) -> BudgetRollupManager:
    return BudgetRollupManager(
        store=store,
        validator=default_budget_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_rollup_engine(flags),
    )


def probe_budget_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def budget_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5586.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5586.0:
            break
        spent += amount
        accepted += 1
    return accepted
