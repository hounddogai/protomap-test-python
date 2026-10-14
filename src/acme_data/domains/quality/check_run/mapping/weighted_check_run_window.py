"""Weighted check run windows: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedCheckRunWindowStatus(StrEnum):
    """Where a weighted check run window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedCheckRunWindow:
    """One weighted check run window, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    freshness_hours: int
    schema_version: int
    attempts: int
    status: WeightedCheckRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCheckRunWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedCheckRunWindowStatus) -> bool:
        match self.status:
            case WeightedCheckRunWindowStatus.NEW:
                match next_:
                    case WeightedCheckRunWindowStatus.FAILED:
                        return True
                return False
            case WeightedCheckRunWindowStatus.QUEUED:
                match next_:
                    case WeightedCheckRunWindowStatus.DONE | WeightedCheckRunWindowStatus.FAILED:
                        return True
                return False
            case WeightedCheckRunWindowStatus.RUNNING:
                match next_:
                    case WeightedCheckRunWindowStatus.FAILED:
                        return True
                return False
            case WeightedCheckRunWindowStatus.DONE:
                return next_ == WeightedCheckRunWindowStatus.FAILED
        return False

    def move_to(self, next_: WeightedCheckRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted check run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted check run window'} {self.code}"

    def projected_total(self) -> float:
        return round(self.threshold * float(self.freshness_hours), 2)

    def copy(self) -> WeightedCheckRunWindow:
        return WeightedCheckRunWindow(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            freshness_hours=self.freshness_hours,
            schema_version=self.schema_version,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_check_run_window(code: str, title: str) -> WeightedCheckRunWindow:
    """Starts a weighted check run window in status new."""
    return WeightedCheckRunWindow(
        code=code,
        title=title,
        threshold=0.0,
        freshness_hours=0,
        schema_version=0,
        attempts=0,
        status=WeightedCheckRunWindowStatus.NEW,
    )


class WeightedCheckRunWindowRule(Protocol):
    """A rule a weighted check run window must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCheckRunWindow) -> list[str]: ...


@dataclass
class WeightedCheckRunWindowTitleLengthRule:
    max_length: int

    def check(self, item: WeightedCheckRunWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCheckRunWindowAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCheckRunWindow) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class WeightedCheckRunWindowRequiredTitleRule:
    message: str

    def check(self, item: WeightedCheckRunWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCheckRunWindowValidator:
    """Runs every rule of a weighted check run window."""

    rules: list[WeightedCheckRunWindowRule]

    def validate(self, item: WeightedCheckRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCheckRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCheckRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_check_run_window_validator() -> WeightedCheckRunWindowValidator:
    return WeightedCheckRunWindowValidator(
        rules=[WeightedCheckRunWindowTitleLengthRule(max_length=120), WeightedCheckRunWindowAttemptsRangeRule(min=80, max=86400), WeightedCheckRunWindowRequiredTitleRule(message="weighted check run window needs a value")],
    )


class WeightedCheckRunWindowStore(Protocol):
    """Keeps weighted check run windows by code."""

    def find(self, code: str) -> WeightedCheckRunWindow | None: ...

    def save(self, item: WeightedCheckRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCheckRunWindow]: ...


@dataclass
class MemoryWeightedCheckRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCheckRunWindow]
    order: list[str]

    def find(self, code: str) -> WeightedCheckRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCheckRunWindow) -> None:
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

    def list(self) -> list[WeightedCheckRunWindow]:
        out: list[WeightedCheckRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_check_run_window_store() -> WeightedCheckRunWindowStore:
    return MemoryWeightedCheckRunWindowStore(items={}, order=[])


@dataclass
class CachedWeightedCheckRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCheckRunWindowStore
    entries: dict[str, WeightedCheckRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCheckRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCheckRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCheckRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCheckRunWindow]:
        return self.inner.list()


def new_cached_weighted_check_run_window_store(
    inner: MemoryWeightedCheckRunWindowStore,
    ttl: int,
    clock: Clock,
) -> WeightedCheckRunWindowStore:
    return CachedWeightedCheckRunWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCheckRunWindowQuery:
    """Selects weighted check run windows. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCheckRunWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCheckRunWindow]) -> list[WeightedCheckRunWindow]:
        matched: list[WeightedCheckRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_check_run_windows(
    store: WeightedCheckRunWindowStore,
    query: WeightedCheckRunWindowQuery,
) -> list[WeightedCheckRunWindow]:
    return query.apply(store.list())


class WeightedCheckRunWindowStep(Protocol):
    """One step of the weighted check run window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCheckRunWindow, value: float) -> float: ...


@dataclass
class MinimumWeightedCheckRunWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedCheckRunWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleWeightedCheckRunWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedCheckRunWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedCheckRunWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCheckRunWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedCheckRunWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCheckRunWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedCheckRunWindowEngine:
    """Runs the weighted check run window steps in order and keeps a trace of each."""

    steps: list[WeightedCheckRunWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedCheckRunWindow) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[WeightedCheckRunWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_check_run_window_engine() -> WeightedCheckRunWindowEngine:
    return WeightedCheckRunWindowEngine(
        steps=[MinimumWeightedCheckRunWindowAdjuster(minimum=7.9), TitleWeightedCheckRunWindowAdjuster(factors={"central": 0.92}), RoundingWeightedCheckRunWindowAdjuster(step=0.25), CapWeightedCheckRunWindowAdjuster(cap=40859.0)],
        trace=[],
        floor=1.2,
        ceiling=67551.9,
    )


@dataclass
class WeightedCheckRunWindowView:
    """How screens and exports show a weighted check run window."""

    code: str
    title_text: str
    threshold: str
    freshness_hours: str
    schema_version_text: str
    attempts: str
    status_label: str


def to_weighted_check_run_window_view(item: WeightedCheckRunWindow) -> WeightedCheckRunWindowView:
    return WeightedCheckRunWindowView(
        code=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        freshness_hours=str(item.freshness_hours),
        schema_version_text=str(item.schema_version),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_check_run_window_views(items: list[WeightedCheckRunWindow]) -> list[WeightedCheckRunWindowView]:
    views: list[WeightedCheckRunWindowView] = []
    for item in items:
        views.append(to_weighted_check_run_window_view(item))
    return views


def sum_weighted_check_run_window_view(view: WeightedCheckRunWindowView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_threshold + float(parsed_freshness_hours) + float(parsed_schema_version)


@dataclass
class WeightedCheckRunWindowReport:
    """Totals of weighted check run windows by title."""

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


def build_weighted_check_run_window_report(
    title: str,
    items: list[WeightedCheckRunWindow],
    clock: Clock,
) -> WeightedCheckRunWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCheckRunWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedCheckRunWindowManager:
    """Moves weighted check run windows through their life cycle and keeps a journal of what it did."""

    store: WeightedCheckRunWindowStore
    validator: WeightedCheckRunWindowValidator
    clock: Clock
    journal: list[str]
    engine: WeightedCheckRunWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted check run window {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCheckRunWindowStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted check run window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCheckRunWindowStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted check run window {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_weighted_check_run_window_manager(
    store: WeightedCheckRunWindowStore,
    clock: Clock,
) -> WeightedCheckRunWindowManager:
    return WeightedCheckRunWindowManager(
        store=store,
        validator=default_weighted_check_run_window_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_check_run_window_engine(),
    )


def weighted_check_run_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_check_run_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19484.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19484.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_check_run_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-check-run-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
