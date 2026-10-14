"""Strict mapping windows: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictMappingWindowStatus(StrEnum):
    """Where a strict mapping window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictMappingWindow:
    """A strict mapping window. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    null_ratio: float
    freshness_hours: int
    summary: str
    amount: float
    version: int
    duration_minutes: int
    reviewer: str
    maximum: float
    status: StrictMappingWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMappingWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictMappingWindowStatus) -> bool:
        match self.status:
            case StrictMappingWindowStatus.OPEN:
                match next_:
                    case StrictMappingWindowStatus.REOPENED:
                        return True
                return False
            case StrictMappingWindowStatus.IN_REVIEW:
                match next_:
                    case StrictMappingWindowStatus.ARCHIVED:
                        return True
                return False
            case StrictMappingWindowStatus.RESOLVED:
                match next_:
                    case StrictMappingWindowStatus.REOPENED | StrictMappingWindowStatus.ARCHIVED:
                        return True
                return False
            case StrictMappingWindowStatus.REOPENED:
                match next_:
                    case StrictMappingWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMappingWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict mapping window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(self.amount + self.null_ratio, 2)

    def copy(self) -> StrictMappingWindow:
        return StrictMappingWindow(
            code=self.code,
            name=self.name,
            margin=self.margin,
            null_ratio=self.null_ratio,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            amount=self.amount,
            version=self.version,
            duration_minutes=self.duration_minutes,
            reviewer=self.reviewer,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_mapping_window(code: str, name: str) -> StrictMappingWindow:
    """Starts a strict mapping window in status open."""
    return StrictMappingWindow(
        code=code,
        name=name,
        margin=0.0,
        null_ratio=0.0,
        freshness_hours=0,
        summary="",
        amount=0.0,
        version=0,
        duration_minutes=0,
        reviewer="",
        maximum=0.0,
        status=StrictMappingWindowStatus.OPEN,
    )


class StrictMappingWindowRule(Protocol):
    """A rule a strict mapping window must pass. Check returns its problems, or none."""

    def check(self, item: StrictMappingWindow) -> list[str]: ...


@dataclass
class StrictMappingWindowMarginRangeRule:
    min: float
    max: float

    def check(self, item: StrictMappingWindow) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictMappingWindowFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: StrictMappingWindow) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class StrictMappingWindowCodeLengthRule:
    max_length: int

    def check(self, item: StrictMappingWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMappingWindowAmountRangeRule:
    min: float
    max: float

    def check(self, item: StrictMappingWindow) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictMappingWindowValidator:
    """Runs every rule of a strict mapping window."""

    rules: list[StrictMappingWindowRule]

    def validate(self, item: StrictMappingWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictMappingWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMappingWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_mapping_window_validator() -> StrictMappingWindowValidator:
    return StrictMappingWindowValidator(
        rules=[StrictMappingWindowMarginRangeRule(min=10.0, max=2344.8), StrictMappingWindowFreshnessHoursRangeRule(min=64, max=80), StrictMappingWindowCodeLengthRule(max_length=86400), StrictMappingWindowAmountRangeRule(min=9.8, max=3493.6)],
    )


class StrictMappingWindowStore(Protocol):
    """Keeps strict mapping windows by code."""

    def find(self, code: str) -> StrictMappingWindow | None: ...

    def save(self, item: StrictMappingWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMappingWindow]: ...


@dataclass
class MemoryStrictMappingWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMappingWindow]
    order: list[str]

    def find(self, code: str) -> StrictMappingWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMappingWindow) -> None:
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

    def list(self) -> list[StrictMappingWindow]:
        out: list[StrictMappingWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_mapping_window_store() -> StrictMappingWindowStore:
    return MemoryStrictMappingWindowStore(items={}, order=[])


@dataclass
class CachedStrictMappingWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMappingWindowStore
    entries: dict[str, StrictMappingWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMappingWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMappingWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMappingWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMappingWindow]:
        return self.inner.list()


def new_cached_strict_mapping_window_store(
    inner: MemoryStrictMappingWindowStore,
    ttl: int,
    clock: Clock,
) -> StrictMappingWindowStore:
    return CachedStrictMappingWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMappingWindowQuery:
    """Selects strict mapping windows. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMappingWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMappingWindow]) -> list[StrictMappingWindow]:
        matched: list[StrictMappingWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_mapping_windows(
    store: StrictMappingWindowStore,
    query: StrictMappingWindowQuery,
) -> list[StrictMappingWindow]:
    return query.apply(store.list())


class StrictMappingWindowModifier(Protocol):
    """One step of the strict mapping window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMappingWindow, value: float) -> float: ...


@dataclass
class NameStrictMappingWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictMappingWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictMappingWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMappingWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictMappingWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictMappingWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictMappingWindowEngine:
    """Runs the strict mapping window steps in order and keeps a trace of each."""

    steps: list[StrictMappingWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictMappingWindow) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictMappingWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_mapping_window_engine() -> StrictMappingWindowEngine:
    return StrictMappingWindowEngine(
        steps=[NameStrictMappingWindowAdjuster(factors={"online": 1.36}), TieredStrictMappingWindowAdjuster(bounds=[1766.0, 3010.0, 9788.0], rates=[1.13, 0.95, 1.1]), RoundingStrictMappingWindowAdjuster(step=5.0)],
        trace=[],
        floor=2.3,
        ceiling=93910.1,
    )


@dataclass
class StrictMappingWindowView:
    """How screens and exports show a strict mapping window."""

    code_text: str
    name: str
    margin_text: str
    null_ratio: str
    freshness_hours: str
    summary: str
    amount: str
    version: str
    duration_minutes: str
    reviewer_text: str
    maximum: str
    status_label: str


def to_strict_mapping_window_view(item: StrictMappingWindow) -> StrictMappingWindowView:
    return StrictMappingWindowView(
        code_text=truncate(item.code, 80),
        name=item.name,
        margin_text=format(item.margin, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        summary=item.summary,
        amount=format(item.amount, ".2f"),
        version=str(item.version),
        duration_minutes=str(item.duration_minutes),
        reviewer_text=item.reviewer,
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_mapping_window_views(items: list[StrictMappingWindow]) -> list[StrictMappingWindowView]:
    views: list[StrictMappingWindowView] = []
    for item in items:
        views.append(to_strict_mapping_window_view(item))
    return views


def sum_strict_mapping_window_view(view: StrictMappingWindowView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_null_ratio = float(view.null_ratio)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_margin + parsed_null_ratio + float(parsed_freshness_hours)


@dataclass
class StrictMappingWindowDesk:
    """Moves strict mapping windows through their life cycle and keeps a journal of what it did."""

    store: StrictMappingWindowStore
    validator: StrictMappingWindowValidator
    clock: Clock
    journal: list[str]
    engine: StrictMappingWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping window {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictMappingWindowStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictMappingWindowStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping window {code} not found")
        result = self.engine.evaluate(item)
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


def new_strict_mapping_window_desk(store: StrictMappingWindowStore, clock: Clock) -> StrictMappingWindowDesk:
    return StrictMappingWindowDesk(
        store=store,
        validator=default_strict_mapping_window_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_mapping_window_engine(),
    )


def strict_mapping_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_mapping_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
