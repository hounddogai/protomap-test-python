"""Experiment rollups: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.variant_manifest.scheduled_variant_template import (
    ScheduledVariantTemplate,
)
from acme_data.domains.experimentation.variant.variant_manifest.strict_variant_manifest import (
    normalize_strict_variant_manifest_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ExperimentRollupStatus(StrEnum):
    """Where a experiment rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentRollup:
    """One experiment rollup, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    unit: str
    bytes_scanned: int
    priority: int
    external_ref: str
    retries: int
    archived: bool
    region: str
    score: float
    status: ExperimentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentRollupStatus) -> bool:
        match self.status:
            case ExperimentRollupStatus.PLANNED:
                match next_:
                    case ExperimentRollupStatus.SCHEDULED:
                        return True
                return False
            case ExperimentRollupStatus.SCHEDULED:
                match next_:
                    case ExperimentRollupStatus.CANCELLED:
                        return True
                return False
            case ExperimentRollupStatus.IN_PROGRESS:
                match next_:
                    case ExperimentRollupStatus.CANCELLED:
                        return True
                return False
            case ExperimentRollupStatus.COMPLETED:
                match next_:
                    case ExperimentRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(float(self.priority) + float(self.bytes_scanned), 2)

    def copy(self) -> ExperimentRollup:
        return ExperimentRollup(
            code=self.code,
            label=self.label,
            channel=self.channel,
            unit=self.unit,
            bytes_scanned=self.bytes_scanned,
            priority=self.priority,
            external_ref=self.external_ref,
            retries=self.retries,
            archived=self.archived,
            region=self.region,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_experiment_rollup(code: str, label: str) -> ExperimentRollup:
    """Starts a experiment rollup in status planned."""
    return ExperimentRollup(
        code=code,
        label=label,
        channel="",
        unit="",
        bytes_scanned=0,
        priority=0,
        external_ref="",
        retries=0,
        archived=False,
        region="",
        score=0.0,
        status=ExperimentRollupStatus.PLANNED,
    )


class ExperimentRollupRule(Protocol):
    """A rule a experiment rollup must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentRollup) -> list[str]: ...


@dataclass
class ExperimentRollupCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentRollupUnitLengthRule:
    max_length: int

    def check(self, item: ExperimentRollup) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentRollupRequiredCodeRule:
    message: str

    def check(self, item: ExperimentRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentRollupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentRollup) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentRollupLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentRollupValidator:
    """Runs every rule of a experiment rollup."""

    rules: list[ExperimentRollupRule]

    def validate(self, item: ExperimentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_rollup_validator() -> ExperimentRollupValidator:
    return ExperimentRollupValidator(
        rules=[ExperimentRollupCodeLengthRule(max_length=3600), ExperimentRollupUnitLengthRule(max_length=1000), ExperimentRollupRequiredCodeRule(message="experiment rollup needs this field"), ExperimentRollupBytesScannedRangeRule(min=32, max=1000), ExperimentRollupLabelLengthRule(max_length=1000)],
    )


class ExperimentRollupStore(Protocol):
    """Keeps experiment rollups by code."""

    def find(self, code: str) -> ExperimentRollup | None: ...

    def save(self, item: ExperimentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentRollup]: ...


@dataclass
class MemoryExperimentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentRollup]
    order: list[str]

    def find(self, code: str) -> ExperimentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentRollup) -> None:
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

    def list(self) -> list[ExperimentRollup]:
        out: list[ExperimentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_rollup_store() -> ExperimentRollupStore:
    return MemoryExperimentRollupStore(items={}, order=[])


@dataclass
class CachedExperimentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentRollupStore
    entries: dict[str, ExperimentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentRollup]:
        return self.inner.list()


def new_cached_experiment_rollup_store(
    inner: MemoryExperimentRollupStore,
    ttl: int,
    clock: Clock,
) -> ExperimentRollupStore:
    return CachedExperimentRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentRollupQuery:
    """Selects experiment rollups. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentRollup]) -> list[ExperimentRollup]:
        matched: list[ExperimentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_rollups(store: ExperimentRollupStore, query: ExperimentRollupQuery) -> list[ExperimentRollup]:
    return query.apply(store.list())


class ExperimentRollupFactor(Protocol):
    """One step of the experiment rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentRollup, value: float) -> float: ...


@dataclass
class ChannelExperimentRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ExperimentRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExperimentRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingExperimentRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumExperimentRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedExperimentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentRollupBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ExperimentRollup, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class ExperimentRollupEngine:
    """Runs the experiment rollup steps in order and keeps a trace of each."""

    steps: list[ExperimentRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExperimentRollup) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_experiment_rollup_engine(flags: Registry) -> ExperimentRollupEngine:
    return ExperimentRollupEngine(
        steps=[ChannelExperimentRollupAdjuster(factors={"central": 1.3, "south": 0.72, "online": 1.33}), TieredExperimentRollupAdjuster(bounds=[1963.0, 2713.0, 9564.0], rates=[0.86, 0.82, 0.93]), RoundingExperimentRollupAdjuster(step=0.5), MinimumExperimentRollupAdjuster(minimum=44.3), FlaggedExperimentRollupAdjuster(flags=flags, flag="experiment-rollup-regional", percent=8.6), ExperimentRollupBytesScannedOffsetAdjuster(weight=0.27)],
        trace=[],
        floor=3.0,
        ceiling=25032.4,
    )


@dataclass
class ExperimentRollupDesk:
    """Moves experiment rollups through their life cycle and keeps a journal of what it did."""

    store: ExperimentRollupStore
    validator: ExperimentRollupValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_experiment_rollup_desk(store: ExperimentRollupStore, clock: Clock, flags: Registry) -> ExperimentRollupDesk:
    return ExperimentRollupDesk(
        store=store,
        validator=default_experiment_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_rollup_engine(flags),
    )


def normalize_experiment_rollup_code(code: str) -> str:
    """Puts a experiment rollup code in its canonical ER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ER-"):
        return clean
    return f"ER-{clean.replace(' ', '-')}"


def merge_experiment_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_variant_templates_for_rollup(items: list[ScheduledVariantTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_experiment_rollups_from_template(items: list[ScheduledVariantTemplate]) -> list[ExperimentRollup]:
    out: list[ExperimentRollup] = []
    for item in items:
        derived = new_experiment_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_experiment_rollup(item: ExperimentRollup) -> str:
    return normalize_strict_variant_manifest_code(item.code)
