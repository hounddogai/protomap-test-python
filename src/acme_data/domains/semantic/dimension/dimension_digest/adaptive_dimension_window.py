"""Adaptive dimension windows: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.entry.global_measure_bundle import GlobalMeasureBundle
from acme_data.domains.semantic.measure.entry.seasonal_measure_threshold import (
    normalize_seasonal_measure_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveDimensionWindowStatus(StrEnum):
    """Where a adaptive dimension window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveDimensionWindow:
    """The record of a adaptive dimension window and its current status."""

    code: str
    title: str
    minimum: float
    row_count: int
    notes: str
    model_id: str
    status: AdaptiveDimensionWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDimensionWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDimensionWindowStatus) -> bool:
        match self.status:
            case AdaptiveDimensionWindowStatus.OPEN:
                match next_:
                    case AdaptiveDimensionWindowStatus.IN_REVIEW | AdaptiveDimensionWindowStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveDimensionWindowStatus.IN_REVIEW:
                match next_:
                    case AdaptiveDimensionWindowStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveDimensionWindowStatus.RESOLVED:
                return next_ == AdaptiveDimensionWindowStatus.REOPENED or next_ == AdaptiveDimensionWindowStatus.ARCHIVED
            case AdaptiveDimensionWindowStatus.REOPENED:
                match next_:
                    case AdaptiveDimensionWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDimensionWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive dimension window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(self.minimum * float(self.row_count), 2)

    def copy(self) -> AdaptiveDimensionWindow:
        return AdaptiveDimensionWindow(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            row_count=self.row_count,
            notes=self.notes,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_dimension_window(code: str, title: str) -> AdaptiveDimensionWindow:
    """Starts a adaptive dimension window in status open."""
    return AdaptiveDimensionWindow(
        code=code,
        title=title,
        minimum=0.0,
        row_count=0,
        notes="",
        model_id="",
        status=AdaptiveDimensionWindowStatus.OPEN,
    )


class AdaptiveDimensionWindowRule(Protocol):
    """A rule a adaptive dimension window must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDimensionWindow) -> list[str]: ...


@dataclass
class AdaptiveDimensionWindowMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDimensionWindow) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDimensionWindowRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDimensionWindow) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDimensionWindowCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveDimensionWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDimensionWindowTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveDimensionWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDimensionWindowValidator:
    """Runs every rule of a adaptive dimension window."""

    rules: list[AdaptiveDimensionWindowRule]

    def validate(self, item: AdaptiveDimensionWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveDimensionWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDimensionWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_dimension_window_validator() -> AdaptiveDimensionWindowValidator:
    return AdaptiveDimensionWindowValidator(
        rules=[AdaptiveDimensionWindowMinimumRangeRule(min=8.0, max=3589.3), AdaptiveDimensionWindowRowCountRangeRule(min=64, max=80), AdaptiveDimensionWindowCodeLengthRule(max_length=16), AdaptiveDimensionWindowTitleLengthRule(max_length=32)],
    )


class AdaptiveDimensionWindowStore(Protocol):
    """Keeps adaptive dimension windows by code."""

    def find(self, code: str) -> AdaptiveDimensionWindow | None: ...

    def save(self, item: AdaptiveDimensionWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDimensionWindow]: ...


@dataclass
class MemoryAdaptiveDimensionWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDimensionWindow]
    order: list[str]

    def find(self, code: str) -> AdaptiveDimensionWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDimensionWindow) -> None:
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

    def list(self) -> list[AdaptiveDimensionWindow]:
        out: list[AdaptiveDimensionWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_dimension_window_store() -> AdaptiveDimensionWindowStore:
    return MemoryAdaptiveDimensionWindowStore(items={}, order=[])


@dataclass
class CachedAdaptiveDimensionWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDimensionWindowStore
    entries: dict[str, AdaptiveDimensionWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDimensionWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDimensionWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDimensionWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDimensionWindow]:
        return self.inner.list()


def new_cached_adaptive_dimension_window_store(
    inner: MemoryAdaptiveDimensionWindowStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDimensionWindowStore:
    return CachedAdaptiveDimensionWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDimensionWindowQuery:
    """Selects adaptive dimension windows. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDimensionWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDimensionWindow]) -> list[AdaptiveDimensionWindow]:
        matched: list[AdaptiveDimensionWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_dimension_windows(
    store: AdaptiveDimensionWindowStore,
    query: AdaptiveDimensionWindowQuery,
) -> list[AdaptiveDimensionWindow]:
    return query.apply(store.list())


class AdaptiveDimensionWindowFactor(Protocol):
    """One step of the adaptive dimension window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDimensionWindow, value: float) -> float: ...


@dataclass
class PercentAdaptiveDimensionWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDimensionWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveDimensionWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDimensionWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptiveDimensionWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveDimensionWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveDimensionWindowMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: AdaptiveDimensionWindow, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredAdaptiveDimensionWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDimensionWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAdaptiveDimensionWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveDimensionWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveDimensionWindowEngine:
    """Runs the adaptive dimension window steps in order and keeps a trace of each."""

    steps: list[AdaptiveDimensionWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveDimensionWindow) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDimensionWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_dimension_window_engine() -> AdaptiveDimensionWindowEngine:
    return AdaptiveDimensionWindowEngine(
        steps=[PercentAdaptiveDimensionWindowAdjuster(percent=3.5), CapAdaptiveDimensionWindowAdjuster(cap=5298.0), RoundingAdaptiveDimensionWindowAdjuster(step=0.05), AdaptiveDimensionWindowMinimumOffsetAdjuster(weight=0.5), TieredAdaptiveDimensionWindowAdjuster(bounds=[3637.0, 5645.0, 6626.0, 9417.0], rates=[0.83, 1.04, 0.99, 0.82]), MinimumAdaptiveDimensionWindowAdjuster(minimum=33.7)],
        trace=[],
        floor=3.6,
        ceiling=14404.4,
    )


@dataclass
class AdaptiveDimensionWindowView:
    """How screens and exports show a adaptive dimension window."""

    code_text: str
    title: str
    minimum: str
    row_count: str
    notes: str
    model_id: str
    status_label: str


def to_adaptive_dimension_window_view(item: AdaptiveDimensionWindow) -> AdaptiveDimensionWindowView:
    return AdaptiveDimensionWindowView(
        code_text=item.code,
        title=item.title,
        minimum=format(item.minimum, ".2f"),
        row_count=str(item.row_count),
        notes=truncate(item.notes, 40),
        model_id=truncate(item.model_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_dimension_window_views(items: list[AdaptiveDimensionWindow]) -> list[AdaptiveDimensionWindowView]:
    views: list[AdaptiveDimensionWindowView] = []
    for item in items:
        views.append(to_adaptive_dimension_window_view(item))
    return views


def sum_adaptive_dimension_window_view(view: AdaptiveDimensionWindowView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_row_count = int(view.row_count)
    return parsed_minimum + float(parsed_row_count)


@dataclass
class AdaptiveDimensionWindowCoordinator:
    """Moves adaptive dimension windows through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDimensionWindowStore
    validator: AdaptiveDimensionWindowValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDimensionWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension window {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDimensionWindowStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDimensionWindowStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension window {code} not found")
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


def new_adaptive_dimension_window_coordinator(
    store: AdaptiveDimensionWindowStore,
    clock: Clock,
) -> AdaptiveDimensionWindowCoordinator:
    return AdaptiveDimensionWindowCoordinator(
        store=store,
        validator=default_adaptive_dimension_window_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_dimension_window_engine(),
    )


def adaptive_dimension_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56943.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56943.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_dimension_window(score: float) -> str:
    """Names the band a adaptive dimension window score falls in."""
    if score < 59.7:
        return "watch"
    if score < 86.9:
        return "high"
    return "minimal"


def probe_adaptive_dimension_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-dimension-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_dimension_window_code(code: str) -> str:
    """Puts a adaptive dimension window code in its canonical ADW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ADW-"):
        return clean
    return f"ADW-{clean.replace(' ', '-')}"


def summarize_global_measure_bundles_for_window(items: list[GlobalMeasureBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_adaptive_dimension_windows_from_bundle(
    items: list[GlobalMeasureBundle],
) -> list[AdaptiveDimensionWindow]:
    out: list[AdaptiveDimensionWindow] = []
    for item in items:
        derived = new_adaptive_dimension_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_adaptive_dimension_window(item: AdaptiveDimensionWindow) -> str:
    return normalize_seasonal_measure_threshold_code(item.code)
