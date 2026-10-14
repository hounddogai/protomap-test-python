"""Scheduled mapping windows: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_entry.mapping_forecast import (
    MappingForecast,
    classify_mapping_forecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledMappingWindowStatus(StrEnum):
    """Where a scheduled mapping window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledMappingWindow:
    """A scheduled mapping window as the mapping team keeps it."""

    code: str
    title: str
    country: str
    grace_days: int
    capacity: int
    watermark: int
    attempts: int
    external_ref: str
    priority: int
    status: ScheduledMappingWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingWindowStatus) -> bool:
        match self.status:
            case ScheduledMappingWindowStatus.OPEN:
                return next_ == ScheduledMappingWindowStatus.RESOLVED or next_ == ScheduledMappingWindowStatus.ARCHIVED
            case ScheduledMappingWindowStatus.IN_REVIEW:
                match next_:
                    case ScheduledMappingWindowStatus.RESOLVED | ScheduledMappingWindowStatus.ARCHIVED:
                        return True
                return False
            case ScheduledMappingWindowStatus.RESOLVED:
                return next_ == ScheduledMappingWindowStatus.REOPENED or next_ == ScheduledMappingWindowStatus.ARCHIVED
            case ScheduledMappingWindowStatus.REOPENED:
                return next_ == ScheduledMappingWindowStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledMappingWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.watermark) + float(self.priority), 2)

    def copy(self) -> ScheduledMappingWindow:
        return ScheduledMappingWindow(
            code=self.code,
            title=self.title,
            country=self.country,
            grace_days=self.grace_days,
            capacity=self.capacity,
            watermark=self.watermark,
            attempts=self.attempts,
            external_ref=self.external_ref,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_mapping_window(code: str, title: str) -> ScheduledMappingWindow:
    """Starts a scheduled mapping window in status open."""
    return ScheduledMappingWindow(
        code=code,
        title=title,
        country="",
        grace_days=0,
        capacity=0,
        watermark=0,
        attempts=0,
        external_ref="",
        priority=0,
        status=ScheduledMappingWindowStatus.OPEN,
    )


class ScheduledMappingWindowRule(Protocol):
    """A rule a scheduled mapping window must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMappingWindow) -> list[str]: ...


@dataclass
class ScheduledMappingWindowAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: ScheduledMappingWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is missing"]
        return []


@dataclass
class ScheduledMappingWindowCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledMappingWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledMappingWindowWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMappingWindow) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMappingWindowValidator:
    """Runs every rule of a scheduled mapping window."""

    rules: list[ScheduledMappingWindowRule]

    def validate(self, item: ScheduledMappingWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMappingWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMappingWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_mapping_window_validator() -> ScheduledMappingWindowValidator:
    return ScheduledMappingWindowValidator(
        rules=[ScheduledMappingWindowAllowedExternalRefRule(allowed=[]), ScheduledMappingWindowCodePrefixRule(prefix="REF"), ScheduledMappingWindowWatermarkRangeRule(min=32, max=255)],
    )


class ScheduledMappingWindowStore(Protocol):
    """Keeps scheduled mapping windows by code."""

    def find(self, code: str) -> ScheduledMappingWindow | None: ...

    def save(self, item: ScheduledMappingWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMappingWindow]: ...


@dataclass
class MemoryScheduledMappingWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMappingWindow]
    order: list[str]

    def find(self, code: str) -> ScheduledMappingWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMappingWindow) -> None:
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

    def list(self) -> list[ScheduledMappingWindow]:
        out: list[ScheduledMappingWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_mapping_window_store() -> ScheduledMappingWindowStore:
    return MemoryScheduledMappingWindowStore(items={}, order=[])


@dataclass
class CachedScheduledMappingWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMappingWindowStore
    entries: dict[str, ScheduledMappingWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMappingWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMappingWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMappingWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMappingWindow]:
        return self.inner.list()


def new_cached_scheduled_mapping_window_store(
    inner: MemoryScheduledMappingWindowStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMappingWindowStore:
    return CachedScheduledMappingWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMappingWindowQuery:
    """Selects scheduled mapping windows. Empty fields match all."""

    country: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMappingWindow) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMappingWindow]) -> list[ScheduledMappingWindow]:
        matched: list[ScheduledMappingWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_mapping_windows(
    store: ScheduledMappingWindowStore,
    query: ScheduledMappingWindowQuery,
) -> list[ScheduledMappingWindow]:
    return query.apply(store.list())


class ScheduledMappingWindowAdjuster(Protocol):
    """One step of the scheduled mapping window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMappingWindow, value: float) -> float: ...


@dataclass
class CapScheduledMappingWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledMappingWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledMappingWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMappingWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledMappingWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMappingWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledMappingWindowEngine:
    """Runs the scheduled mapping window steps in order and keeps a trace of each."""

    steps: list[ScheduledMappingWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledMappingWindow) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMappingWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_mapping_window_engine(flags: Registry) -> ScheduledMappingWindowEngine:
    return ScheduledMappingWindowEngine(
        steps=[CapScheduledMappingWindowAdjuster(cap=15640.0), FlaggedScheduledMappingWindowAdjuster(flags=flags, flag="scheduled-mapping-window-fallback", percent=-2.3), RoundingScheduledMappingWindowAdjuster(step=0.25)],
        trace=[],
        floor=4.0,
        ceiling=42231.4,
    )


def scheduled_mapping_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_mapping_window(score: float) -> str:
    """Names the band a scheduled mapping window score falls in."""
    if score < 64.9:
        return "high"
    if score < 68.1:
        return "elevated"
    return "low"


def scheduled_mapping_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83525.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83525.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_mapping_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_mapping_forecasts_for_window(items: list[MappingForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_mapping_windows_from_forecast(items: list[MappingForecast]) -> list[ScheduledMappingWindow]:
    out: list[ScheduledMappingWindow] = []
    for item in items:
        derived = new_scheduled_mapping_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_scheduled_mapping_window(item: ScheduledMappingWindow) -> str:
    return classify_mapping_forecast(item.effective_total())
