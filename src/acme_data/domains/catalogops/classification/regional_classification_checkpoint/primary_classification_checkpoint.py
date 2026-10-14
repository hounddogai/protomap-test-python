"""Primary classification checkpoints: the record, its validation rules, stores, calculation, views, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryClassificationCheckpointStatus(StrEnum):
    """Where a primary classification checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryClassificationCheckpoint:
    """A primary classification checkpoint as the classification team keeps it."""

    code: str
    label: str
    source: str
    bytes_scanned: int
    active: bool
    column: str
    segment: str
    status: PrimaryClassificationCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryClassificationCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryClassificationCheckpointStatus) -> bool:
        match self.status:
            case PrimaryClassificationCheckpointStatus.NEW:
                return next_ == PrimaryClassificationCheckpointStatus.FAILED
            case PrimaryClassificationCheckpointStatus.QUEUED:
                match next_:
                    case PrimaryClassificationCheckpointStatus.RUNNING | PrimaryClassificationCheckpointStatus.DONE:
                        return True
                return False
            case PrimaryClassificationCheckpointStatus.RUNNING:
                return next_ == PrimaryClassificationCheckpointStatus.FAILED
            case PrimaryClassificationCheckpointStatus.DONE:
                match next_:
                    case PrimaryClassificationCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryClassificationCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary classification checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> PrimaryClassificationCheckpoint:
        return PrimaryClassificationCheckpoint(
            code=self.code,
            label=self.label,
            source=self.source,
            bytes_scanned=self.bytes_scanned,
            active=self.active,
            column=self.column,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_classification_checkpoint(code: str, label: str) -> PrimaryClassificationCheckpoint:
    """Starts a primary classification checkpoint in status new."""
    return PrimaryClassificationCheckpoint(
        code=code,
        label=label,
        source="",
        bytes_scanned=0,
        active=False,
        column="",
        segment="",
        status=PrimaryClassificationCheckpointStatus.NEW,
    )


class PrimaryClassificationCheckpointRule(Protocol):
    """A rule a primary classification checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryClassificationCheckpoint) -> list[str]: ...


@dataclass
class PrimaryClassificationCheckpointRequiredLabelRule:
    message: str

    def check(self, item: PrimaryClassificationCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryClassificationCheckpointRequiredCodeRule:
    message: str

    def check(self, item: PrimaryClassificationCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryClassificationCheckpointColumnLengthRule:
    max_length: int

    def check(self, item: PrimaryClassificationCheckpoint) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryClassificationCheckpointRequiredSourceRule:
    message: str

    def check(self, item: PrimaryClassificationCheckpoint) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryClassificationCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryClassificationCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryClassificationCheckpointValidator:
    """Runs every rule of a primary classification checkpoint."""

    rules: list[PrimaryClassificationCheckpointRule]

    def validate(self, item: PrimaryClassificationCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryClassificationCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryClassificationCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_classification_checkpoint_validator() -> PrimaryClassificationCheckpointValidator:
    return PrimaryClassificationCheckpointValidator(
        rules=[PrimaryClassificationCheckpointRequiredLabelRule(message="primary classification checkpoint needs a value"), PrimaryClassificationCheckpointRequiredCodeRule(message="primary classification checkpoint needs a value"), PrimaryClassificationCheckpointColumnLengthRule(max_length=32), PrimaryClassificationCheckpointRequiredSourceRule(message="primary classification checkpoint needs this field"), PrimaryClassificationCheckpointCodeLengthRule(max_length=16)],
    )


class PrimaryClassificationCheckpointStore(Protocol):
    """Keeps primary classification checkpoints by code."""

    def find(self, code: str) -> PrimaryClassificationCheckpoint | None: ...

    def save(self, item: PrimaryClassificationCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryClassificationCheckpoint]: ...


@dataclass
class MemoryPrimaryClassificationCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryClassificationCheckpoint]
    order: list[str]

    def find(self, code: str) -> PrimaryClassificationCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryClassificationCheckpoint) -> None:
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

    def list(self) -> list[PrimaryClassificationCheckpoint]:
        out: list[PrimaryClassificationCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_classification_checkpoint_store() -> PrimaryClassificationCheckpointStore:
    return MemoryPrimaryClassificationCheckpointStore(items={}, order=[])


@dataclass
class CachedPrimaryClassificationCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryClassificationCheckpointStore
    entries: dict[str, PrimaryClassificationCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryClassificationCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryClassificationCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryClassificationCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryClassificationCheckpoint]:
        return self.inner.list()


def new_cached_primary_classification_checkpoint_store(
    inner: MemoryPrimaryClassificationCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PrimaryClassificationCheckpointStore:
    return CachedPrimaryClassificationCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryClassificationCheckpointQuery:
    """Selects primary classification checkpoints. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryClassificationCheckpoint) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryClassificationCheckpoint]) -> list[PrimaryClassificationCheckpoint]:
        matched: list[PrimaryClassificationCheckpoint] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_classification_checkpoints(
    store: PrimaryClassificationCheckpointStore,
    query: PrimaryClassificationCheckpointQuery,
) -> list[PrimaryClassificationCheckpoint]:
    return query.apply(store.list())


class PrimaryClassificationCheckpointStep(Protocol):
    """One step of the primary classification checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryClassificationCheckpoint, value: float) -> float: ...


@dataclass
class RoundingPrimaryClassificationCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryClassificationCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPrimaryClassificationCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryClassificationCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourcePrimaryClassificationCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryClassificationCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPrimaryClassificationCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryClassificationCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryClassificationCheckpointBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: PrimaryClassificationCheckpoint, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class FlaggedPrimaryClassificationCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryClassificationCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryClassificationCheckpointEngine:
    """Runs the primary classification checkpoint steps in order and keeps a trace of each."""

    steps: list[PrimaryClassificationCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryClassificationCheckpoint) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryClassificationCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_classification_checkpoint_engine(flags: Registry) -> PrimaryClassificationCheckpointEngine:
    return PrimaryClassificationCheckpointEngine(
        steps=[RoundingPrimaryClassificationCheckpointAdjuster(step=0.5), PercentPrimaryClassificationCheckpointAdjuster(percent=-20.1), SourcePrimaryClassificationCheckpointAdjuster(factors={"retail": 0.8}), CapPrimaryClassificationCheckpointAdjuster(cap=40722.0), PrimaryClassificationCheckpointBytesScannedOffsetAdjuster(weight=0.37), FlaggedPrimaryClassificationCheckpointAdjuster(flags=flags, flag="primary-classification-checkpoint-strict", percent=1.2)],
        trace=[],
        floor=4.2,
        ceiling=31340.3,
    )


@dataclass
class PrimaryClassificationCheckpointView:
    """How screens and exports show a primary classification checkpoint."""

    code: str
    label_text: str
    source: str
    bytes_scanned: str
    active: str
    column_text: str
    segment: str
    status_label: str


def to_primary_classification_checkpoint_view(
    item: PrimaryClassificationCheckpoint,
) -> PrimaryClassificationCheckpointView:
    return PrimaryClassificationCheckpointView(
        code=item.code,
        label_text=item.label,
        source=item.source,
        bytes_scanned=str(item.bytes_scanned),
        active=f"{item.active}",
        column_text=item.column,
        segment=truncate(item.segment, 64),
        status_label=f"{item.status}".upper(),
    )


def to_primary_classification_checkpoint_views(
    items: list[PrimaryClassificationCheckpoint],
) -> list[PrimaryClassificationCheckpointView]:
    views: list[PrimaryClassificationCheckpointView] = []
    for item in items:
        views.append(to_primary_classification_checkpoint_view(item))
    return views


def sum_primary_classification_checkpoint_view(view: PrimaryClassificationCheckpointView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


def primary_classification_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_primary_classification_checkpoint(score: float) -> str:
    """Names the band a primary classification checkpoint score falls in."""
    if score < 6.7:
        return "low"
    if score < 31.8:
        return "elevated"
    return "ok"


def primary_classification_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98351.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98351.0:
            break
        spent += amount
        accepted += 1
    return accepted
