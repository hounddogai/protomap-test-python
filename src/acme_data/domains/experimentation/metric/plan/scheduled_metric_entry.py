"""Scheduled metric entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ScheduledMetricEntryStatus(StrEnum):
    """Where a scheduled metric entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledMetricEntry:
    """One scheduled metric entry, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    sample_rate: float
    duration_minutes: int
    window_days: int
    weight: float
    freshness_hours: int
    score: float
    status: ScheduledMetricEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMetricEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMetricEntryStatus) -> bool:
        match self.status:
            case ScheduledMetricEntryStatus.NEW:
                match next_:
                    case ScheduledMetricEntryStatus.QUEUED | ScheduledMetricEntryStatus.FAILED:
                        return True
                return False
            case ScheduledMetricEntryStatus.QUEUED:
                return next_ == ScheduledMetricEntryStatus.FAILED
            case ScheduledMetricEntryStatus.RUNNING:
                return next_ == ScheduledMetricEntryStatus.DONE or next_ == ScheduledMetricEntryStatus.FAILED
            case ScheduledMetricEntryStatus.DONE:
                match next_:
                    case ScheduledMetricEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMetricEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled metric entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled metric entry'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.weight * float(self.retries), 2)

    def copy(self) -> ScheduledMetricEntry:
        return ScheduledMetricEntry(
            code=self.code,
            title=self.title,
            retries=self.retries,
            sample_rate=self.sample_rate,
            duration_minutes=self.duration_minutes,
            window_days=self.window_days,
            weight=self.weight,
            freshness_hours=self.freshness_hours,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_metric_entry(code: str, title: str) -> ScheduledMetricEntry:
    """Starts a scheduled metric entry in status new."""
    return ScheduledMetricEntry(
        code=code,
        title=title,
        retries=0,
        sample_rate=0.0,
        duration_minutes=0,
        window_days=0,
        weight=0.0,
        freshness_hours=0,
        score=0.0,
        status=ScheduledMetricEntryStatus.NEW,
    )


class ScheduledMetricEntryRule(Protocol):
    """A rule a scheduled metric entry must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMetricEntry) -> list[str]: ...


@dataclass
class ScheduledMetricEntryDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMetricEntry) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMetricEntryCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledMetricEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledMetricEntryCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledMetricEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMetricEntryWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMetricEntry) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMetricEntryValidator:
    """Runs every rule of a scheduled metric entry."""

    rules: list[ScheduledMetricEntryRule]

    def validate(self, item: ScheduledMetricEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledMetricEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMetricEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_metric_entry_validator() -> ScheduledMetricEntryValidator:
    return ScheduledMetricEntryValidator(
        rules=[ScheduledMetricEntryDurationMinutesRangeRule(min=16, max=16), ScheduledMetricEntryCodePrefixRule(prefix="X"), ScheduledMetricEntryCodeLengthRule(max_length=255), ScheduledMetricEntryWindowDaysRangeRule(min=120, max=1000)],
    )


class ScheduledMetricEntryStore(Protocol):
    """Keeps scheduled metric entries by code."""

    def find(self, code: str) -> ScheduledMetricEntry | None: ...

    def save(self, item: ScheduledMetricEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMetricEntry]: ...


@dataclass
class MemoryScheduledMetricEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMetricEntry]
    order: list[str]

    def find(self, code: str) -> ScheduledMetricEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMetricEntry) -> None:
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

    def list(self) -> list[ScheduledMetricEntry]:
        out: list[ScheduledMetricEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_metric_entry_store() -> ScheduledMetricEntryStore:
    return MemoryScheduledMetricEntryStore(items={}, order=[])


@dataclass
class CachedScheduledMetricEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMetricEntryStore
    entries: dict[str, ScheduledMetricEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMetricEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMetricEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMetricEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMetricEntry]:
        return self.inner.list()


def new_cached_scheduled_metric_entry_store(
    inner: MemoryScheduledMetricEntryStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMetricEntryStore:
    return CachedScheduledMetricEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMetricEntryQuery:
    """Selects scheduled metric entries. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMetricEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMetricEntry]) -> list[ScheduledMetricEntry]:
        matched: list[ScheduledMetricEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_metric_entries(
    store: ScheduledMetricEntryStore,
    query: ScheduledMetricEntryQuery,
) -> list[ScheduledMetricEntry]:
    return query.apply(store.list())


class ScheduledMetricEntryStep(Protocol):
    """One step of the scheduled metric entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMetricEntry, value: float) -> float: ...


@dataclass
class FlaggedScheduledMetricEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMetricEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduledMetricEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMetricEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleScheduledMetricEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledMetricEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledMetricEntryEngine:
    """Runs the scheduled metric entry steps in order and keeps a trace of each."""

    steps: list[ScheduledMetricEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledMetricEntry) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMetricEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_metric_entry_engine(flags: Registry) -> ScheduledMetricEntryEngine:
    return ScheduledMetricEntryEngine(
        steps=[FlaggedScheduledMetricEntryAdjuster(flags=flags, flag="scheduled-metric-entry-manual", percent=-2.9), PercentScheduledMetricEntryAdjuster(percent=7.8), TitleScheduledMetricEntryAdjuster(factors={"online": 0.77, "west": 1.05, "north": 1.04})],
        trace=[],
        floor=2.9,
        ceiling=12962.2,
    )


@dataclass
class ScheduledMetricEntryWorkflow:
    """Moves scheduled metric entries through their life cycle and keeps a journal of what it did."""

    store: ScheduledMetricEntryStore
    validator: ScheduledMetricEntryValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledMetricEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled metric entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledMetricEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled metric entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledMetricEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled metric entry {code} not found")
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


def new_scheduled_metric_entry_workflow(
    store: ScheduledMetricEntryStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledMetricEntryWorkflow:
    return ScheduledMetricEntryWorkflow(
        store=store,
        validator=default_scheduled_metric_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_metric_entry_engine(flags),
    )


def scheduled_metric_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_metric_entry(score: float) -> str:
    """Names the band a scheduled metric entry score falls in."""
    if score < 2.6:
        return "medium"
    if score < 44.9:
        return "minimal"
    if score < 87.6:
        return "high"
    return "elevated"


def scheduled_metric_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_scheduled_metric_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
