"""Manual experiment tiers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualExperimentTierStatus(StrEnum):
    """Where a manual experiment tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualExperimentTier:
    """The record of a manual experiment tier and its current status."""

    code: str
    title: str
    duration_minutes: int
    row_count: int
    updated_at: int
    status: ManualExperimentTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExperimentTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualExperimentTierStatus) -> bool:
        match self.status:
            case ManualExperimentTierStatus.OPEN:
                return next_ == ManualExperimentTierStatus.ARCHIVED
            case ManualExperimentTierStatus.IN_REVIEW:
                return next_ == ManualExperimentTierStatus.ARCHIVED
            case ManualExperimentTierStatus.RESOLVED:
                return next_ == ManualExperimentTierStatus.REOPENED or next_ == ManualExperimentTierStatus.ARCHIVED
            case ManualExperimentTierStatus.REOPENED:
                return next_ == ManualExperimentTierStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualExperimentTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual experiment tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_value(self) -> float:
        return round(float(self.duration_minutes) + float(self.row_count), 2)

    def copy(self) -> ManualExperimentTier:
        return ManualExperimentTier(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_experiment_tier(code: str, title: str) -> ManualExperimentTier:
    """Starts a manual experiment tier in status open."""
    return ManualExperimentTier(
        code=code,
        title=title,
        duration_minutes=0,
        row_count=0,
        updated_at=0,
        status=ManualExperimentTierStatus.OPEN,
    )


class ManualExperimentTierRule(Protocol):
    """A rule a manual experiment tier must pass. Check returns its problems, or none."""

    def check(self, item: ManualExperimentTier) -> list[str]: ...


@dataclass
class ManualExperimentTierDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ManualExperimentTier) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ManualExperimentTierAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ManualExperimentTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class ManualExperimentTierRequiredCodeRule:
    message: str

    def check(self, item: ManualExperimentTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExperimentTierUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualExperimentTier) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualExperimentTierCodeLengthRule:
    max_length: int

    def check(self, item: ManualExperimentTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExperimentTierTitleLengthRule:
    max_length: int

    def check(self, item: ManualExperimentTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExperimentTierValidator:
    """Runs every rule of a manual experiment tier."""

    rules: list[ManualExperimentTierRule]

    def validate(self, item: ManualExperimentTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualExperimentTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExperimentTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_experiment_tier_validator() -> ManualExperimentTierValidator:
    return ManualExperimentTierValidator(
        rules=[ManualExperimentTierDurationMinutesRangeRule(min=80, max=3600), ManualExperimentTierAllowedTitleRule(allowed=["pending", "rolling", "lenient"]), ManualExperimentTierRequiredCodeRule(message="manual experiment tier needs an entry"), ManualExperimentTierUpdatedAtRangeRule(min=80, max=3600), ManualExperimentTierCodeLengthRule(max_length=120), ManualExperimentTierTitleLengthRule(max_length=255)],
    )


class ManualExperimentTierStore(Protocol):
    """Keeps manual experiment tiers by code."""

    def find(self, code: str) -> ManualExperimentTier | None: ...

    def save(self, item: ManualExperimentTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExperimentTier]: ...


@dataclass
class MemoryManualExperimentTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExperimentTier]
    order: list[str]

    def find(self, code: str) -> ManualExperimentTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExperimentTier) -> None:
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

    def list(self) -> list[ManualExperimentTier]:
        out: list[ManualExperimentTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_experiment_tier_store() -> ManualExperimentTierStore:
    return MemoryManualExperimentTierStore(items={}, order=[])


@dataclass
class CachedManualExperimentTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExperimentTierStore
    entries: dict[str, ManualExperimentTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExperimentTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExperimentTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExperimentTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExperimentTier]:
        return self.inner.list()


def new_cached_manual_experiment_tier_store(
    inner: MemoryManualExperimentTierStore,
    ttl: int,
    clock: Clock,
) -> ManualExperimentTierStore:
    return CachedManualExperimentTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExperimentTierQuery:
    """Selects manual experiment tiers. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExperimentTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExperimentTier]) -> list[ManualExperimentTier]:
        matched: list[ManualExperimentTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_experiment_tiers(
    store: ManualExperimentTierStore,
    query: ManualExperimentTierQuery,
) -> list[ManualExperimentTier]:
    return query.apply(store.list())


class ManualExperimentTierStep(Protocol):
    """One step of the manual experiment tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExperimentTier, value: float) -> float: ...


@dataclass
class TieredManualExperimentTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualExperimentTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualExperimentTierDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ManualExperimentTier, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class PercentManualExperimentTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualExperimentTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualExperimentTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualExperimentTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualExperimentTierEngine:
    """Runs the manual experiment tier steps in order and keeps a trace of each."""

    steps: list[ManualExperimentTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualExperimentTier) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ManualExperimentTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_experiment_tier_engine() -> ManualExperimentTierEngine:
    return ManualExperimentTierEngine(
        steps=[TieredManualExperimentTierAdjuster(bounds=[2369.0, 3079.0, 4274.0, 7004.0], rates=[0.89, 0.9, 1.17, 1.16]), ManualExperimentTierDurationMinutesOffsetAdjuster(weight=1.85), PercentManualExperimentTierAdjuster(percent=6.6), MinimumManualExperimentTierAdjuster(minimum=25.1)],
        trace=[],
        floor=3.2,
        ceiling=70474.6,
    )


@dataclass
class ManualExperimentTierView:
    """How screens and exports show a manual experiment tier."""

    code: str
    title_text: str
    duration_minutes_text: str
    row_count: str
    updated_at_text: str
    status_label: str


def to_manual_experiment_tier_view(item: ManualExperimentTier) -> ManualExperimentTierView:
    return ManualExperimentTierView(
        code=item.code,
        title_text=truncate(item.title, 120),
        duration_minutes_text=str(item.duration_minutes),
        row_count=str(item.row_count),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_experiment_tier_views(items: list[ManualExperimentTier]) -> list[ManualExperimentTierView]:
    views: list[ManualExperimentTierView] = []
    for item in items:
        views.append(to_manual_experiment_tier_view(item))
    return views


def sum_manual_experiment_tier_view(view: ManualExperimentTierView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_row_count = int(view.row_count)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_duration_minutes) + float(parsed_row_count) + float(parsed_updated_at)


@dataclass
class ManualExperimentTierReport:
    """Totals of manual experiment tiers by title."""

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


def build_manual_experiment_tier_report(
    title: str,
    items: list[ManualExperimentTier],
    clock: Clock,
) -> ManualExperimentTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualExperimentTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_experiment_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def manual_experiment_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_experiment_tier_code(code: str) -> str:
    """Puts a manual experiment tier code in its canonical MET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MET-"):
        return clean
    return f"MET-{clean.replace(' ', '-')}"
