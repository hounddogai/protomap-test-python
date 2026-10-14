"""Fallback schedule mappings: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.snapshot_agreement.rolling_snapshot_agreement import (
    RollingSnapshotAgreement,
    rolling_snapshot_agreement_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackScheduleMappingStatus(StrEnum):
    """Where a fallback schedule mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackScheduleMapping:
    """A fallback schedule mapping as the schedule team keeps it."""

    code: str
    title: str
    updated_at: int
    accuracy: float
    window_days: int
    threshold: float
    ratio: float
    contact_email: str
    duration_minutes: int
    status: FallbackScheduleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackScheduleMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackScheduleMappingStatus) -> bool:
        match self.status:
            case FallbackScheduleMappingStatus.IDLE:
                return next_ == FallbackScheduleMappingStatus.READY
            case FallbackScheduleMappingStatus.WARMING:
                return next_ == FallbackScheduleMappingStatus.READY
            case FallbackScheduleMappingStatus.READY:
                match next_:
                    case FallbackScheduleMappingStatus.DRAINING | FallbackScheduleMappingStatus.STOPPED:
                        return True
                return False
            case FallbackScheduleMappingStatus.DRAINING:
                match next_:
                    case FallbackScheduleMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackScheduleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schedule mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(float(self.duration_minutes) - float(self.updated_at), 2)

    def copy(self) -> FallbackScheduleMapping:
        return FallbackScheduleMapping(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            window_days=self.window_days,
            threshold=self.threshold,
            ratio=self.ratio,
            contact_email=self.contact_email,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_schedule_mapping(code: str, title: str) -> FallbackScheduleMapping:
    """Starts a fallback schedule mapping in status idle."""
    return FallbackScheduleMapping(
        code=code,
        title=title,
        updated_at=0,
        accuracy=0.0,
        window_days=0,
        threshold=0.0,
        ratio=0.0,
        contact_email="",
        duration_minutes=0,
        status=FallbackScheduleMappingStatus.IDLE,
    )


class FallbackScheduleMappingRule(Protocol):
    """A rule a fallback schedule mapping must pass. Check returns its problems, or none."""

    def check(self, item: FallbackScheduleMapping) -> list[str]: ...


@dataclass
class FallbackScheduleMappingCodeLengthRule:
    max_length: int

    def check(self, item: FallbackScheduleMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackScheduleMappingThresholdRangeRule:
    min: float
    max: float

    def check(self, item: FallbackScheduleMapping) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackScheduleMappingRequiredContactEmailRule:
    message: str

    def check(self, item: FallbackScheduleMapping) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackScheduleMappingRequiredTitleRule:
    message: str

    def check(self, item: FallbackScheduleMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackScheduleMappingCodePrefixRule:
    prefix: str

    def check(self, item: FallbackScheduleMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackScheduleMappingAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: FallbackScheduleMapping) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class FallbackScheduleMappingValidator:
    """Runs every rule of a fallback schedule mapping."""

    rules: list[FallbackScheduleMappingRule]

    def validate(self, item: FallbackScheduleMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackScheduleMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackScheduleMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schedule_mapping_validator() -> FallbackScheduleMappingValidator:
    return FallbackScheduleMappingValidator(
        rules=[FallbackScheduleMappingCodeLengthRule(max_length=255), FallbackScheduleMappingThresholdRangeRule(min=4.5, max=3256.6), FallbackScheduleMappingRequiredContactEmailRule(message="fallback schedule mapping needs this field"), FallbackScheduleMappingRequiredTitleRule(message="fallback schedule mapping needs a value"), FallbackScheduleMappingCodePrefixRule(prefix="REF"), FallbackScheduleMappingAccuracyRangeRule(min=3.1, max=3123.4)],
    )


class FallbackScheduleMappingStore(Protocol):
    """Keeps fallback schedule mappings by code."""

    def find(self, code: str) -> FallbackScheduleMapping | None: ...

    def save(self, item: FallbackScheduleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackScheduleMapping]: ...


@dataclass
class MemoryFallbackScheduleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackScheduleMapping]
    order: list[str]

    def find(self, code: str) -> FallbackScheduleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackScheduleMapping) -> None:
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

    def list(self) -> list[FallbackScheduleMapping]:
        out: list[FallbackScheduleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_schedule_mapping_store() -> FallbackScheduleMappingStore:
    return MemoryFallbackScheduleMappingStore(items={}, order=[])


@dataclass
class CachedFallbackScheduleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackScheduleMappingStore
    entries: dict[str, FallbackScheduleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackScheduleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackScheduleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackScheduleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackScheduleMapping]:
        return self.inner.list()


def new_cached_fallback_schedule_mapping_store(
    inner: MemoryFallbackScheduleMappingStore,
    ttl: int,
    clock: Clock,
) -> FallbackScheduleMappingStore:
    return CachedFallbackScheduleMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackScheduleMappingQuery:
    """Selects fallback schedule mappings. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackScheduleMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackScheduleMapping]) -> list[FallbackScheduleMapping]:
        matched: list[FallbackScheduleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_schedule_mappings(
    store: FallbackScheduleMappingStore,
    query: FallbackScheduleMappingQuery,
) -> list[FallbackScheduleMapping]:
    return query.apply(store.list())


class FallbackScheduleMappingFactor(Protocol):
    """One step of the fallback schedule mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackScheduleMapping, value: float) -> float: ...


@dataclass
class CapFallbackScheduleMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackScheduleMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackScheduleMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackScheduleMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackScheduleMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackScheduleMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleFallbackScheduleMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackScheduleMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackScheduleMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackScheduleMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackScheduleMappingRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: FallbackScheduleMapping, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class FallbackScheduleMappingEngine:
    """Runs the fallback schedule mapping steps in order and keeps a trace of each."""

    steps: list[FallbackScheduleMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackScheduleMapping) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackScheduleMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_schedule_mapping_engine(flags: Registry) -> FallbackScheduleMappingEngine:
    return FallbackScheduleMappingEngine(
        steps=[CapFallbackScheduleMappingAdjuster(cap=25544.0), MinimumFallbackScheduleMappingAdjuster(minimum=11.0), FlaggedFallbackScheduleMappingAdjuster(flags=flags, flag="fallback-schedule-mapping-seasonal", percent=-8.2), TitleFallbackScheduleMappingAdjuster(factors={"central": 0.86, "west": 1.14}), PercentFallbackScheduleMappingAdjuster(percent=10.4), FallbackScheduleMappingRatioOffsetAdjuster(weight=0.45)],
        trace=[],
        floor=3.5,
        ceiling=67089.8,
    )


@dataclass
class FallbackScheduleMappingView:
    """How screens and exports show a fallback schedule mapping."""

    code: str
    title: str
    updated_at: str
    accuracy: str
    window_days: str
    threshold_text: str
    ratio_text: str
    contact_email: str
    duration_minutes: str
    status_label: str


def to_fallback_schedule_mapping_view(item: FallbackScheduleMapping) -> FallbackScheduleMappingView:
    return FallbackScheduleMappingView(
        code=item.code,
        title=item.title,
        updated_at=str(item.updated_at),
        accuracy=format(item.accuracy, ".2f"),
        window_days=str(item.window_days),
        threshold_text=format(item.threshold, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        contact_email=item.contact_email,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_schedule_mapping_views(items: list[FallbackScheduleMapping]) -> list[FallbackScheduleMappingView]:
    views: list[FallbackScheduleMappingView] = []
    for item in items:
        views.append(to_fallback_schedule_mapping_view(item))
    return views


def sum_fallback_schedule_mapping_view(view: FallbackScheduleMappingView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_accuracy = float(view.accuracy)
    parsed_window_days = int(view.window_days)
    return float(parsed_updated_at) + parsed_accuracy + float(parsed_window_days)


@dataclass
class FallbackScheduleMappingReport:
    """Totals of fallback schedule mappings by title."""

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


def build_fallback_schedule_mapping_report(
    title: str,
    items: list[FallbackScheduleMapping],
    clock: Clock,
) -> FallbackScheduleMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackScheduleMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackScheduleMappingWorkflow:
    """Moves fallback schedule mappings through their life cycle and keeps a journal of what it did."""

    store: FallbackScheduleMappingStore
    validator: FallbackScheduleMappingValidator
    clock: Clock
    journal: list[str]
    engine: FallbackScheduleMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schedule mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackScheduleMappingStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schedule mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackScheduleMappingStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schedule mapping {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_schedule_mapping_workflow(
    store: FallbackScheduleMappingStore,
    clock: Clock,
    flags: Registry,
) -> FallbackScheduleMappingWorkflow:
    return FallbackScheduleMappingWorkflow(
        store=store,
        validator=default_fallback_schedule_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_schedule_mapping_engine(flags),
    )


def fallback_schedule_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80702.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80702.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_schedule_mapping_code(code: str) -> str:
    """Puts a fallback schedule mapping code in its canonical FSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSM-"):
        return clean
    return f"FSM-{clean.replace(' ', '-')}"


def classify_fallback_schedule_mapping(score: float) -> str:
    """Names the band a fallback schedule mapping score falls in."""
    if score < 21.6:
        return "high"
    if score < 48.9:
        return "low"
    return "elevated"


def summarize_rolling_snapshot_agreements_for_mapping(items: list[RollingSnapshotAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_fallback_schedule_mappings_from_agreement(
    items: list[RollingSnapshotAgreement],
) -> list[FallbackScheduleMapping]:
    out: list[FallbackScheduleMapping] = []
    for item in items:
        derived = new_fallback_schedule_mapping(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_fallback_schedule_mapping(item: FallbackScheduleMapping) -> str:
    return rolling_snapshot_agreement_bucket(item.net_value())
