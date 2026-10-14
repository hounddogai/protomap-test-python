"""Strict exposure checkpoints: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.tiered_analysis_notice.default_analysis_claim import (
    DefaultAnalysisClaim,
)
from acme_data.domains.experimentation.analysis.tiered_analysis_notice.scheduled_analysis_profile import (
    normalize_scheduled_analysis_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictExposureCheckpointStatus(StrEnum):
    """Where a strict exposure checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictExposureCheckpoint:
    """One strict exposure checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    version: int
    description: str
    timezone: str
    watermark: int
    active: bool
    channel: str
    status: StrictExposureCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExposureCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictExposureCheckpointStatus) -> bool:
        match self.status:
            case StrictExposureCheckpointStatus.NEW:
                return next_ == StrictExposureCheckpointStatus.DONE
            case StrictExposureCheckpointStatus.QUEUED:
                match next_:
                    case StrictExposureCheckpointStatus.RUNNING | StrictExposureCheckpointStatus.FAILED:
                        return True
                return False
            case StrictExposureCheckpointStatus.RUNNING:
                match next_:
                    case StrictExposureCheckpointStatus.DONE | StrictExposureCheckpointStatus.FAILED:
                        return True
                return False
            case StrictExposureCheckpointStatus.DONE:
                match next_:
                    case StrictExposureCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictExposureCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict exposure checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'strict exposure checkpoint'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.watermark) - self.maximum, 2)

    def copy(self) -> StrictExposureCheckpoint:
        return StrictExposureCheckpoint(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            version=self.version,
            description=self.description,
            timezone=self.timezone,
            watermark=self.watermark,
            active=self.active,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_exposure_checkpoint(code: str, title: str) -> StrictExposureCheckpoint:
    """Starts a strict exposure checkpoint in status new."""
    return StrictExposureCheckpoint(
        code=code,
        title=title,
        maximum=0.0,
        version=0,
        description="",
        timezone="",
        watermark=0,
        active=False,
        channel="",
        status=StrictExposureCheckpointStatus.NEW,
    )


class StrictExposureCheckpointRule(Protocol):
    """A rule a strict exposure checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StrictExposureCheckpoint) -> list[str]: ...


@dataclass
class StrictExposureCheckpointRequiredCodeRule:
    message: str

    def check(self, item: StrictExposureCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExposureCheckpointActiveGuardRule:
    limit: float

    def check(self, item: StrictExposureCheckpoint) -> list[str]:
        if item.active and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while active"]
        return []


@dataclass
class StrictExposureCheckpointVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictExposureCheckpoint) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictExposureCheckpointWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StrictExposureCheckpoint) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictExposureCheckpointValidator:
    """Runs every rule of a strict exposure checkpoint."""

    rules: list[StrictExposureCheckpointRule]

    def validate(self, item: StrictExposureCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictExposureCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExposureCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_exposure_checkpoint_validator() -> StrictExposureCheckpointValidator:
    return StrictExposureCheckpointValidator(
        rules=[StrictExposureCheckpointRequiredCodeRule(message="strict exposure checkpoint needs an entry"), StrictExposureCheckpointActiveGuardRule(limit=1.7), StrictExposureCheckpointVersionRangeRule(min=32, max=32), StrictExposureCheckpointWatermarkRangeRule(min=64, max=1000)],
    )


class StrictExposureCheckpointStore(Protocol):
    """Keeps strict exposure checkpoints by code."""

    def find(self, code: str) -> StrictExposureCheckpoint | None: ...

    def save(self, item: StrictExposureCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExposureCheckpoint]: ...


@dataclass
class MemoryStrictExposureCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExposureCheckpoint]
    order: list[str]

    def find(self, code: str) -> StrictExposureCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExposureCheckpoint) -> None:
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

    def list(self) -> list[StrictExposureCheckpoint]:
        out: list[StrictExposureCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_exposure_checkpoint_store() -> StrictExposureCheckpointStore:
    return MemoryStrictExposureCheckpointStore(items={}, order=[])


@dataclass
class CachedStrictExposureCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExposureCheckpointStore
    entries: dict[str, StrictExposureCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExposureCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExposureCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExposureCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExposureCheckpoint]:
        return self.inner.list()


def new_cached_strict_exposure_checkpoint_store(
    inner: MemoryStrictExposureCheckpointStore,
    ttl: int,
    clock: Clock,
) -> StrictExposureCheckpointStore:
    return CachedStrictExposureCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExposureCheckpointQuery:
    """Selects strict exposure checkpoints. Empty fields match all."""

    channel: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExposureCheckpoint) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExposureCheckpoint]) -> list[StrictExposureCheckpoint]:
        matched: list[StrictExposureCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_exposure_checkpoints(
    store: StrictExposureCheckpointStore,
    query: StrictExposureCheckpointQuery,
) -> list[StrictExposureCheckpoint]:
    return query.apply(store.list())


class StrictExposureCheckpointModifier(Protocol):
    """One step of the strict exposure checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExposureCheckpoint, value: float) -> float: ...


@dataclass
class TieredStrictExposureCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictExposureCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictExposureCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictExposureCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictExposureCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictExposureCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictExposureCheckpointEngine:
    """Runs the strict exposure checkpoint steps in order and keeps a trace of each."""

    steps: list[StrictExposureCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictExposureCheckpoint) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictExposureCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_exposure_checkpoint_engine() -> StrictExposureCheckpointEngine:
    return StrictExposureCheckpointEngine(
        steps=[TieredStrictExposureCheckpointAdjuster(bounds=[5925.0, 6361.0], rates=[0.92, 0.95]), MinimumStrictExposureCheckpointAdjuster(minimum=23.0), PercentStrictExposureCheckpointAdjuster(percent=-1.0)],
        trace=[],
        floor=0.7,
        ceiling=66983.9,
    )


@dataclass
class StrictExposureCheckpointReport:
    """Totals of strict exposure checkpoints by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_strict_exposure_checkpoint_report(
    title: str,
    items: list[StrictExposureCheckpoint],
    clock: Clock,
) -> StrictExposureCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictExposureCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictExposureCheckpointWorkflow:
    """Moves strict exposure checkpoints through their life cycle and keeps a journal of what it did."""

    store: StrictExposureCheckpointStore
    validator: StrictExposureCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: StrictExposureCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict exposure checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictExposureCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict exposure checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictExposureCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict exposure checkpoint {code} not found")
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


def new_strict_exposure_checkpoint_workflow(
    store: StrictExposureCheckpointStore,
    clock: Clock,
) -> StrictExposureCheckpointWorkflow:
    return StrictExposureCheckpointWorkflow(
        store=store,
        validator=default_strict_exposure_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_exposure_checkpoint_engine(),
    )


def strict_exposure_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_exposure_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_strict_exposure_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_analysis_claims_for_checkpoint(items: list[DefaultAnalysisClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_strict_exposure_checkpoints_from_claim(
    items: list[DefaultAnalysisClaim],
) -> list[StrictExposureCheckpoint]:
    out: list[StrictExposureCheckpoint] = []
    for item in items:
        derived = new_strict_exposure_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_strict_exposure_checkpoint(item: StrictExposureCheckpoint) -> str:
    return normalize_scheduled_analysis_profile_code(item.code)
