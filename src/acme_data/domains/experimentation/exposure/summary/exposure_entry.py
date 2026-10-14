"""Exposure entries: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.targets.experiment_slot import ExperimentSlot
from acme_data.domains.experimentation.experiment.targets.experiment_target import experiment_target_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ExposureEntryStatus(StrEnum):
    """Where a exposure entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureEntry:
    """The record of a exposure entry and its current status."""

    code: str
    label: str
    created_at: int
    margin: float
    rate: float
    model_id: str
    revision: int
    segment: str
    batch_size: int
    attempts: int
    maximum: float
    status: ExposureEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureEntryStatus) -> bool:
        match self.status:
            case ExposureEntryStatus.NEW:
                match next_:
                    case ExposureEntryStatus.QUEUED:
                        return True
                return False
            case ExposureEntryStatus.QUEUED:
                return next_ == ExposureEntryStatus.DONE
            case ExposureEntryStatus.RUNNING:
                match next_:
                    case ExposureEntryStatus.FAILED:
                        return True
                return False
            case ExposureEntryStatus.DONE:
                return next_ == ExposureEntryStatus.FAILED
        return False

    def move_to(self, next_: ExposureEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'exposure entry'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.revision) * float(self.batch_size), 2)

    def copy(self) -> ExposureEntry:
        return ExposureEntry(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            margin=self.margin,
            rate=self.rate,
            model_id=self.model_id,
            revision=self.revision,
            segment=self.segment,
            batch_size=self.batch_size,
            attempts=self.attempts,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_exposure_entry(code: str, label: str) -> ExposureEntry:
    """Starts a exposure entry in status new."""
    return ExposureEntry(
        code=code,
        label=label,
        created_at=0,
        margin=0.0,
        rate=0.0,
        model_id="",
        revision=0,
        segment="",
        batch_size=0,
        attempts=0,
        maximum=0.0,
        status=ExposureEntryStatus.NEW,
    )


class ExposureEntryRule(Protocol):
    """A rule a exposure entry must pass. Check returns its problems, or none."""

    def check(self, item: ExposureEntry) -> list[str]: ...


@dataclass
class ExposureEntryLabelLengthRule:
    max_length: int

    def check(self, item: ExposureEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureEntryRequiredLabelRule:
    message: str

    def check(self, item: ExposureEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: ExposureEntry) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureEntryRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ExposureEntry) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ExposureEntryValidator:
    """Runs every rule of a exposure entry."""

    rules: list[ExposureEntryRule]

    def validate(self, item: ExposureEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_entry_validator() -> ExposureEntryValidator:
    return ExposureEntryValidator(
        rules=[ExposureEntryLabelLengthRule(max_length=32), ExposureEntryRequiredLabelRule(message="exposure entry needs a value"), ExposureEntryRateRangeRule(min=7.7, max=3630.6), ExposureEntryRevisionRangeRule(min=80, max=86400)],
    )


class ExposureEntryStore(Protocol):
    """Keeps exposure entries by code."""

    def find(self, code: str) -> ExposureEntry | None: ...

    def save(self, item: ExposureEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureEntry]: ...


@dataclass
class MemoryExposureEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureEntry]
    order: list[str]

    def find(self, code: str) -> ExposureEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureEntry) -> None:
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

    def list(self) -> list[ExposureEntry]:
        out: list[ExposureEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_entry_store() -> ExposureEntryStore:
    return MemoryExposureEntryStore(items={}, order=[])


@dataclass
class CachedExposureEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureEntryStore
    entries: dict[str, ExposureEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureEntry]:
        return self.inner.list()


def new_cached_exposure_entry_store(inner: MemoryExposureEntryStore, ttl: int, clock: Clock) -> ExposureEntryStore:
    return CachedExposureEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureEntryQuery:
    """Selects exposure entries. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureEntry) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureEntry]) -> list[ExposureEntry]:
        matched: list[ExposureEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_entries(store: ExposureEntryStore, query: ExposureEntryQuery) -> list[ExposureEntry]:
    return query.apply(store.list())


class ExposureEntryAdjuster(Protocol):
    """One step of the exposure entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureEntry, value: float) -> float: ...


@dataclass
class PercentExposureEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedExposureEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExposureEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExposureEntryBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ExposureEntry, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CapExposureEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentExposureEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ExposureEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExposureEntryEngine:
    """Runs the exposure entry steps in order and keeps a trace of each."""

    steps: list[ExposureEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExposureEntry) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_exposure_entry_engine(flags: Registry) -> ExposureEntryEngine:
    return ExposureEntryEngine(
        steps=[PercentExposureEntryAdjuster(percent=0.8), FlaggedExposureEntryAdjuster(flags=flags, flag="exposure-entry-fallback", percent=-8.9), RoundingExposureEntryAdjuster(step=0.1), ExposureEntryBatchSizeOffsetAdjuster(weight=1.81), CapExposureEntryAdjuster(cap=6642.0), SegmentExposureEntryAdjuster(factors={"central": 1.02})],
        trace=[],
        floor=4.1,
        ceiling=98754.3,
    )


@dataclass
class ExposureEntryView:
    """How screens and exports show a exposure entry."""

    code_text: str
    label_text: str
    created_at: str
    margin: str
    rate: str
    model_id_text: str
    revision: str
    segment: str
    batch_size: str
    attempts_text: str
    maximum: str
    status_label: str


def to_exposure_entry_view(item: ExposureEntry) -> ExposureEntryView:
    return ExposureEntryView(
        code_text=item.code,
        label_text=item.label,
        created_at=str(item.created_at),
        margin=format(item.margin, ".2f"),
        rate=format(item.rate, ".2f"),
        model_id_text=item.model_id,
        revision=str(item.revision),
        segment=item.segment,
        batch_size=str(item.batch_size),
        attempts_text=str(item.attempts),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_entry_views(items: list[ExposureEntry]) -> list[ExposureEntryView]:
    views: list[ExposureEntryView] = []
    for item in items:
        views.append(to_exposure_entry_view(item))
    return views


def sum_exposure_entry_view(view: ExposureEntryView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_margin = float(view.margin)
    parsed_rate = float(view.rate)
    return float(parsed_created_at) + parsed_margin + parsed_rate


@dataclass
class ExposureEntryCoordinator:
    """Moves exposure entries through their life cycle and keeps a journal of what it did."""

    store: ExposureEntryStore
    validator: ExposureEntryValidator
    clock: Clock
    journal: list[str]
    engine: ExposureEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure entry {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_exposure_entry_coordinator(
    store: ExposureEntryStore,
    clock: Clock,
    flags: Registry,
) -> ExposureEntryCoordinator:
    return ExposureEntryCoordinator(
        store=store,
        validator=default_exposure_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_entry_engine(flags),
    )


def merge_exposure_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def exposure_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_experiment_slots_for_entry(items: list[ExperimentSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_exposure_entries_from_slot(items: list[ExperimentSlot]) -> list[ExposureEntry]:
    out: list[ExposureEntry] = []
    for item in items:
        derived = new_exposure_entry(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_exposure_entry(item: ExposureEntry) -> str:
    return experiment_target_bucket(item.adjusted_volume())
