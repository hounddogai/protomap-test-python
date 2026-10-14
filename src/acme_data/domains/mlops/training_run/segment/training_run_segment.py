"""Training run segments: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TrainingRunSegmentStatus(StrEnum):
    """Where a training run segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TrainingRunSegment:
    """The record of a training run segment and its current status."""

    code: str
    label: str
    grace_days: int
    rate: float
    row_count: int
    archived: bool
    checksum: str
    sample_rate: float
    active: bool
    status: TrainingRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunSegmentStatus) -> bool:
        match self.status:
            case TrainingRunSegmentStatus.NEW:
                return next_ == TrainingRunSegmentStatus.QUEUED
            case TrainingRunSegmentStatus.QUEUED:
                return next_ == TrainingRunSegmentStatus.DONE
            case TrainingRunSegmentStatus.RUNNING:
                match next_:
                    case TrainingRunSegmentStatus.FAILED:
                        return True
                return False
            case TrainingRunSegmentStatus.DONE:
                match next_:
                    case TrainingRunSegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'training run segment'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.row_count) * self.rate, 2)

    def copy(self) -> TrainingRunSegment:
        return TrainingRunSegment(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            rate=self.rate,
            row_count=self.row_count,
            archived=self.archived,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_training_run_segment(code: str, label: str) -> TrainingRunSegment:
    """Starts a training run segment in status new."""
    return TrainingRunSegment(
        code=code,
        label=label,
        grace_days=0,
        rate=0.0,
        row_count=0,
        archived=False,
        checksum="",
        sample_rate=0.0,
        active=False,
        status=TrainingRunSegmentStatus.NEW,
    )


class TrainingRunSegmentRule(Protocol):
    """A rule a training run segment must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunSegment) -> list[str]: ...


@dataclass
class TrainingRunSegmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunSegment) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunSegmentCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunSegmentRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunSegmentRateRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunSegment) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunSegmentCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunSegmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunSegment) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunSegmentValidator:
    """Runs every rule of a training run segment."""

    rules: list[TrainingRunSegmentRule]

    def validate(self, item: TrainingRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_segment_validator() -> TrainingRunSegmentValidator:
    return TrainingRunSegmentValidator(
        rules=[TrainingRunSegmentSampleRateRangeRule(min=6.3, max=1673.3), TrainingRunSegmentCodePrefixRule(prefix="X"), TrainingRunSegmentRequiredCodeRule(message="training run segment needs this field"), TrainingRunSegmentRateRangeRule(min=8.2, max=2864.8), TrainingRunSegmentCodeLengthRule(max_length=80), TrainingRunSegmentRowCountRangeRule(min=80, max=86400)],
    )


class TrainingRunSegmentStore(Protocol):
    """Keeps training run segments by code."""

    def find(self, code: str) -> TrainingRunSegment | None: ...

    def save(self, item: TrainingRunSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunSegment]: ...


@dataclass
class MemoryTrainingRunSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunSegment]
    order: list[str]

    def find(self, code: str) -> TrainingRunSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunSegment) -> None:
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

    def list(self) -> list[TrainingRunSegment]:
        out: list[TrainingRunSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_segment_store() -> TrainingRunSegmentStore:
    return MemoryTrainingRunSegmentStore(items={}, order=[])


@dataclass
class CachedTrainingRunSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunSegmentStore
    entries: dict[str, TrainingRunSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunSegment]:
        return self.inner.list()


def new_cached_training_run_segment_store(
    inner: MemoryTrainingRunSegmentStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunSegmentStore:
    return CachedTrainingRunSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunSegmentQuery:
    """Selects training run segments. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunSegment]) -> list[TrainingRunSegment]:
        matched: list[TrainingRunSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_segments(
    store: TrainingRunSegmentStore,
    query: TrainingRunSegmentQuery,
) -> list[TrainingRunSegment]:
    return query.apply(store.list())


class TrainingRunSegmentModifier(Protocol):
    """One step of the training run segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunSegment, value: float) -> float: ...


@dataclass
class FlaggedTrainingRunSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTrainingRunSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTrainingRunSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTrainingRunSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TrainingRunSegmentSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: TrainingRunSegment, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TrainingRunSegmentEngine:
    """Runs the training run segment steps in order and keeps a trace of each."""

    steps: list[TrainingRunSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TrainingRunSegment) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_training_run_segment_engine(flags: Registry) -> TrainingRunSegmentEngine:
    return TrainingRunSegmentEngine(
        steps=[FlaggedTrainingRunSegmentAdjuster(flags=flags, flag="training-run-segment-tiered", percent=4.7), PercentTrainingRunSegmentAdjuster(percent=-4.9), TieredTrainingRunSegmentAdjuster(bounds=[821.0, 5388.0], rates=[1.01, 0.88]), CapTrainingRunSegmentAdjuster(cap=8877.0), TrainingRunSegmentSampleRateOffsetAdjuster(weight=0.73)],
        trace=[],
        floor=2.0,
        ceiling=32113.6,
    )


@dataclass
class TrainingRunSegmentView:
    """How screens and exports show a training run segment."""

    code: str
    label: str
    grace_days: str
    rate_text: str
    row_count: str
    archived_text: str
    checksum_text: str
    sample_rate_text: str
    active: str
    status_label: str


def to_training_run_segment_view(item: TrainingRunSegment) -> TrainingRunSegmentView:
    return TrainingRunSegmentView(
        code=item.code,
        label=item.label,
        grace_days=str(item.grace_days),
        rate_text=format(item.rate, ".2f"),
        row_count=str(item.row_count),
        archived_text=f"{item.archived}",
        checksum_text=truncate(item.checksum, 64),
        sample_rate_text=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_training_run_segment_views(items: list[TrainingRunSegment]) -> list[TrainingRunSegmentView]:
    views: list[TrainingRunSegmentView] = []
    for item in items:
        views.append(to_training_run_segment_view(item))
    return views


def sum_training_run_segment_view(view: TrainingRunSegmentView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_rate = float(view.rate_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_grace_days) + parsed_rate + float(parsed_row_count)


@dataclass
class TrainingRunSegmentWorkflow:
    """Moves training run segments through their life cycle and keeps a journal of what it did."""

    store: TrainingRunSegmentStore
    validator: TrainingRunSegmentValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run segment {code} not found")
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


def new_training_run_segment_workflow(
    store: TrainingRunSegmentStore,
    clock: Clock,
    flags: Registry,
) -> TrainingRunSegmentWorkflow:
    return TrainingRunSegmentWorkflow(
        store=store,
        validator=default_training_run_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_segment_engine(flags),
    )


def merge_training_run_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def training_run_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_training_run_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3317.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3317.0:
            break
        spent += amount
        accepted += 1
    return accepted
