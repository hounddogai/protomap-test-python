"""Lenient query cost windows: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.mapping.chargeback_baseline import ChargebackBaseline
from acme_data.domains.costops.chargeback.mapping.regional_chargeback_summary import (
    regional_chargeback_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientQueryCostWindowStatus(StrEnum):
    """Where a lenient query cost window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientQueryCostWindow:
    """A lenient query cost window. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    description: str
    unit: str
    category: str
    attributes: dict[str, str]
    column: str
    score: float
    status: LenientQueryCostWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQueryCostWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientQueryCostWindowStatus) -> bool:
        match self.status:
            case LenientQueryCostWindowStatus.PLANNED:
                match next_:
                    case LenientQueryCostWindowStatus.CANCELLED:
                        return True
                return False
            case LenientQueryCostWindowStatus.SCHEDULED:
                return next_ == LenientQueryCostWindowStatus.CANCELLED
            case LenientQueryCostWindowStatus.IN_PROGRESS:
                return next_ == LenientQueryCostWindowStatus.COMPLETED or next_ == LenientQueryCostWindowStatus.CANCELLED
            case LenientQueryCostWindowStatus.COMPLETED:
                match next_:
                    case LenientQueryCostWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientQueryCostWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient query cost window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient query cost window'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LenientQueryCostWindow:
        return LenientQueryCostWindow(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            description=self.description,
            unit=self.unit,
            category=self.category,
            attributes=self.attributes,
            column=self.column,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_query_cost_window(code: str, title: str) -> LenientQueryCostWindow:
    """Starts a lenient query cost window in status planned."""
    return LenientQueryCostWindow(
        code=code,
        title=title,
        contact_email="",
        description="",
        unit="",
        category="",
        attributes={},
        column="",
        score=0.0,
        status=LenientQueryCostWindowStatus.PLANNED,
    )


class LenientQueryCostWindowRule(Protocol):
    """A rule a lenient query cost window must pass. Check returns its problems, or none."""

    def check(self, item: LenientQueryCostWindow) -> list[str]: ...


@dataclass
class LenientQueryCostWindowScoreRangeRule:
    min: float
    max: float

    def check(self, item: LenientQueryCostWindow) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientQueryCostWindowContactEmailLengthRule:
    max_length: int

    def check(self, item: LenientQueryCostWindow) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientQueryCostWindowRequiredContactEmailRule:
    message: str

    def check(self, item: LenientQueryCostWindow) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientQueryCostWindowValidator:
    """Runs every rule of a lenient query cost window."""

    rules: list[LenientQueryCostWindowRule]

    def validate(self, item: LenientQueryCostWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientQueryCostWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientQueryCostWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_query_cost_window_validator() -> LenientQueryCostWindowValidator:
    return LenientQueryCostWindowValidator(
        rules=[LenientQueryCostWindowScoreRangeRule(min=9.0, max=3926.9), LenientQueryCostWindowContactEmailLengthRule(max_length=80), LenientQueryCostWindowRequiredContactEmailRule(message="lenient query cost window needs a value")],
    )


class LenientQueryCostWindowStore(Protocol):
    """Keeps lenient query cost windows by code."""

    def find(self, code: str) -> LenientQueryCostWindow | None: ...

    def save(self, item: LenientQueryCostWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientQueryCostWindow]: ...


@dataclass
class MemoryLenientQueryCostWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientQueryCostWindow]
    order: list[str]

    def find(self, code: str) -> LenientQueryCostWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientQueryCostWindow) -> None:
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

    def list(self) -> list[LenientQueryCostWindow]:
        out: list[LenientQueryCostWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_query_cost_window_store() -> LenientQueryCostWindowStore:
    return MemoryLenientQueryCostWindowStore(items={}, order=[])


@dataclass
class CachedLenientQueryCostWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientQueryCostWindowStore
    entries: dict[str, LenientQueryCostWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientQueryCostWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientQueryCostWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientQueryCostWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientQueryCostWindow]:
        return self.inner.list()


def new_cached_lenient_query_cost_window_store(
    inner: MemoryLenientQueryCostWindowStore,
    ttl: int,
    clock: Clock,
) -> LenientQueryCostWindowStore:
    return CachedLenientQueryCostWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientQueryCostWindowQuery:
    """Selects lenient query cost windows. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientQueryCostWindow) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientQueryCostWindow]) -> list[LenientQueryCostWindow]:
        matched: list[LenientQueryCostWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_query_cost_windows(
    store: LenientQueryCostWindowStore,
    query: LenientQueryCostWindowQuery,
) -> list[LenientQueryCostWindow]:
    return query.apply(store.list())


class LenientQueryCostWindowStep(Protocol):
    """One step of the lenient query cost window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientQueryCostWindow, value: float) -> float: ...


@dataclass
class PercentLenientQueryCostWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientQueryCostWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientQueryCostWindowScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: LenientQueryCostWindow, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class TieredLenientQueryCostWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientQueryCostWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientQueryCostWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientQueryCostWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientQueryCostWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientQueryCostWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientQueryCostWindowEngine:
    """Runs the lenient query cost window steps in order and keeps a trace of each."""

    steps: list[LenientQueryCostWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientQueryCostWindow) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LenientQueryCostWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_query_cost_window_engine(flags: Registry) -> LenientQueryCostWindowEngine:
    return LenientQueryCostWindowEngine(
        steps=[PercentLenientQueryCostWindowAdjuster(percent=-1.1), LenientQueryCostWindowScoreOffsetAdjuster(weight=0.59), TieredLenientQueryCostWindowAdjuster(bounds=[543.0, 5899.0], rates=[0.89, 1.0]), FlaggedLenientQueryCostWindowAdjuster(flags=flags, flag="lenient-query-cost-window-legacy", percent=2.3), RoundingLenientQueryCostWindowAdjuster(step=0.1)],
        trace=[],
        floor=0.1,
        ceiling=15969.0,
    )


@dataclass
class LenientQueryCostWindowReport:
    """Totals of lenient query cost windows by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_lenient_query_cost_window_report(
    title: str,
    items: list[LenientQueryCostWindow],
    clock: Clock,
) -> LenientQueryCostWindowReport:
    groups: dict[str, list[LenientQueryCostWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientQueryCostWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LenientQueryCostWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientQueryCostWindowCoordinator:
    """Moves lenient query cost windows through their life cycle and keeps a journal of what it did."""

    store: LenientQueryCostWindowStore
    validator: LenientQueryCostWindowValidator
    clock: Clock
    journal: list[str]
    engine: LenientQueryCostWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient query cost window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientQueryCostWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient query cost window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientQueryCostWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient query cost window {code} not found")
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


def new_lenient_query_cost_window_coordinator(
    store: LenientQueryCostWindowStore,
    clock: Clock,
    flags: Registry,
) -> LenientQueryCostWindowCoordinator:
    return LenientQueryCostWindowCoordinator(
        store=store,
        validator=default_lenient_query_cost_window_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_query_cost_window_engine(flags),
    )


def merge_lenient_query_cost_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_query_cost_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20070.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20070.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_query_cost_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def lenient_query_cost_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_chargeback_baselines_for_window(items: list[ChargebackBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_lenient_query_cost_windows_from_baseline(
    items: list[ChargebackBaseline],
) -> list[LenientQueryCostWindow]:
    out: list[LenientQueryCostWindow] = []
    for item in items:
        derived = new_lenient_query_cost_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_lenient_query_cost_window(item: LenientQueryCostWindow) -> str:
    return regional_chargeback_summary_bucket(item.measured_value())
