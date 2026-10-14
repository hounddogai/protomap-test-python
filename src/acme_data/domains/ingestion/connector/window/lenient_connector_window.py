"""Lenient connector windows: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.ledger.connector_ledger import ConnectorLedger, classify_connector_ledger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientConnectorWindowStatus(StrEnum):
    """Where a lenient connector window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientConnectorWindow:
    """The record of a lenient connector window and its current status."""

    code: str
    title: str
    priority: int
    rate: float
    budget: float
    status: LenientConnectorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConnectorWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientConnectorWindowStatus) -> bool:
        match self.status:
            case LenientConnectorWindowStatus.NEW:
                match next_:
                    case LenientConnectorWindowStatus.FAILED:
                        return True
                return False
            case LenientConnectorWindowStatus.QUEUED:
                match next_:
                    case LenientConnectorWindowStatus.RUNNING | LenientConnectorWindowStatus.FAILED:
                        return True
                return False
            case LenientConnectorWindowStatus.RUNNING:
                match next_:
                    case LenientConnectorWindowStatus.DONE:
                        return True
                return False
            case LenientConnectorWindowStatus.DONE:
                match next_:
                    case LenientConnectorWindowStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientConnectorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient connector window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.priority) + self.budget, 2)

    def copy(self) -> LenientConnectorWindow:
        return LenientConnectorWindow(
            code=self.code,
            title=self.title,
            priority=self.priority,
            rate=self.rate,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_connector_window(code: str, title: str) -> LenientConnectorWindow:
    """Starts a lenient connector window in status new."""
    return LenientConnectorWindow(
        code=code,
        title=title,
        priority=0,
        rate=0.0,
        budget=0.0,
        status=LenientConnectorWindowStatus.NEW,
    )


class LenientConnectorWindowRule(Protocol):
    """A rule a lenient connector window must pass. Check returns its problems, or none."""

    def check(self, item: LenientConnectorWindow) -> list[str]: ...


@dataclass
class LenientConnectorWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientConnectorWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class LenientConnectorWindowCodeLengthRule:
    max_length: int

    def check(self, item: LenientConnectorWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConnectorWindowBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LenientConnectorWindow) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientConnectorWindowValidator:
    """Runs every rule of a lenient connector window."""

    rules: list[LenientConnectorWindowRule]

    def validate(self, item: LenientConnectorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientConnectorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConnectorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_connector_window_validator() -> LenientConnectorWindowValidator:
    return LenientConnectorWindowValidator(
        rules=[LenientConnectorWindowAllowedCodeRule(allowed=["lenient"]), LenientConnectorWindowCodeLengthRule(max_length=64), LenientConnectorWindowBudgetRangeRule(min=6.6, max=534.9)],
    )


class LenientConnectorWindowStore(Protocol):
    """Keeps lenient connector windows by code."""

    def find(self, code: str) -> LenientConnectorWindow | None: ...

    def save(self, item: LenientConnectorWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientConnectorWindow]: ...


@dataclass
class MemoryLenientConnectorWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientConnectorWindow]
    order: list[str]

    def find(self, code: str) -> LenientConnectorWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientConnectorWindow) -> None:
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

    def list(self) -> list[LenientConnectorWindow]:
        out: list[LenientConnectorWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_connector_window_store() -> LenientConnectorWindowStore:
    return MemoryLenientConnectorWindowStore(items={}, order=[])


@dataclass
class CachedLenientConnectorWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientConnectorWindowStore
    entries: dict[str, LenientConnectorWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientConnectorWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientConnectorWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientConnectorWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientConnectorWindow]:
        return self.inner.list()


def new_cached_lenient_connector_window_store(
    inner: MemoryLenientConnectorWindowStore,
    ttl: int,
    clock: Clock,
) -> LenientConnectorWindowStore:
    return CachedLenientConnectorWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientConnectorWindowQuery:
    """Selects lenient connector windows. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientConnectorWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientConnectorWindow]) -> list[LenientConnectorWindow]:
        matched: list[LenientConnectorWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_connector_windows(
    store: LenientConnectorWindowStore,
    query: LenientConnectorWindowQuery,
) -> list[LenientConnectorWindow]:
    return query.apply(store.list())


class LenientConnectorWindowStep(Protocol):
    """One step of the lenient connector window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientConnectorWindow, value: float) -> float: ...


@dataclass
class PercentLenientConnectorWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientConnectorWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleLenientConnectorWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientConnectorWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLenientConnectorWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientConnectorWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientConnectorWindowEngine:
    """Runs the lenient connector window steps in order and keeps a trace of each."""

    steps: list[LenientConnectorWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientConnectorWindow) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientConnectorWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_connector_window_engine() -> LenientConnectorWindowEngine:
    return LenientConnectorWindowEngine(
        steps=[PercentLenientConnectorWindowAdjuster(percent=24.5), TitleLenientConnectorWindowAdjuster(factors={"south": 0.71, "online": 0.95, "central": 0.77}), MinimumLenientConnectorWindowAdjuster(minimum=47.8)],
        trace=[],
        floor=0.3,
        ceiling=7446.9,
    )


@dataclass
class LenientConnectorWindowView:
    """How screens and exports show a lenient connector window."""

    code_text: str
    title: str
    priority_text: str
    rate: str
    budget: str
    status_label: str


def to_lenient_connector_window_view(item: LenientConnectorWindow) -> LenientConnectorWindowView:
    return LenientConnectorWindowView(
        code_text=item.code,
        title=truncate(item.title, 120),
        priority_text=str(item.priority),
        rate=format(item.rate, ".2f"),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_connector_window_views(items: list[LenientConnectorWindow]) -> list[LenientConnectorWindowView]:
    views: list[LenientConnectorWindowView] = []
    for item in items:
        views.append(to_lenient_connector_window_view(item))
    return views


def sum_lenient_connector_window_view(view: LenientConnectorWindowView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_rate = float(view.rate)
    parsed_budget = float(view.budget)
    return float(parsed_priority) + parsed_rate + parsed_budget


@dataclass
class LenientConnectorWindowReport:
    """Totals of lenient connector windows by title."""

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


def build_lenient_connector_window_report(
    title: str,
    items: list[LenientConnectorWindow],
    clock: Clock,
) -> LenientConnectorWindowReport:
    groups: dict[str, list[LenientConnectorWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientConnectorWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return LenientConnectorWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientConnectorWindowService:
    """Moves lenient connector windows through their life cycle and keeps a journal of what it did."""

    store: LenientConnectorWindowStore
    validator: LenientConnectorWindowValidator
    clock: Clock
    journal: list[str]
    engine: LenientConnectorWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient connector window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientConnectorWindowStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient connector window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientConnectorWindowStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient connector window {code} not found")
        result = self.engine.run(item)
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


def new_lenient_connector_window_service(
    store: LenientConnectorWindowStore,
    clock: Clock,
) -> LenientConnectorWindowService:
    return LenientConnectorWindowService(
        store=store,
        validator=default_lenient_connector_window_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_connector_window_engine(),
    )


def lenient_connector_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70745.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70745.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_connector_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_connector_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-connector-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_connector_ledgers_for_window(items: list[ConnectorLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_lenient_connector_windows_from_ledger(items: list[ConnectorLedger]) -> list[LenientConnectorWindow]:
    out: list[LenientConnectorWindow] = []
    for item in items:
        derived = new_lenient_connector_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_lenient_connector_window(item: LenientConnectorWindow) -> str:
    return classify_connector_ledger(item.weighted_value())
