"""Lenient training run snapshots: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientTrainingRunSnapshotStatus(StrEnum):
    """Where a lenient training run snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientTrainingRunSnapshot:
    """A lenient training run snapshot as the training run team keeps it."""

    code: str
    label: str
    version: int
    active: bool
    archived: bool
    sequence: int
    tags: list[str]
    unit: str
    maximum: float
    rate: float
    cost: float
    status: LenientTrainingRunSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTrainingRunSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientTrainingRunSnapshotStatus) -> bool:
        match self.status:
            case LenientTrainingRunSnapshotStatus.DRAFT:
                match next_:
                    case LenientTrainingRunSnapshotStatus.PENDING | LenientTrainingRunSnapshotStatus.CLOSED:
                        return True
                return False
            case LenientTrainingRunSnapshotStatus.PENDING:
                match next_:
                    case LenientTrainingRunSnapshotStatus.ACTIVE | LenientTrainingRunSnapshotStatus.SUSPENDED:
                        return True
                return False
            case LenientTrainingRunSnapshotStatus.ACTIVE:
                match next_:
                    case LenientTrainingRunSnapshotStatus.SUSPENDED | LenientTrainingRunSnapshotStatus.CLOSED:
                        return True
                return False
            case LenientTrainingRunSnapshotStatus.SUSPENDED:
                return next_ == LenientTrainingRunSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: LenientTrainingRunSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient training run snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.version) - self.rate, 2)

    def copy(self) -> LenientTrainingRunSnapshot:
        return LenientTrainingRunSnapshot(
            code=self.code,
            label=self.label,
            version=self.version,
            active=self.active,
            archived=self.archived,
            sequence=self.sequence,
            tags=self.tags,
            unit=self.unit,
            maximum=self.maximum,
            rate=self.rate,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_training_run_snapshot(code: str, label: str) -> LenientTrainingRunSnapshot:
    """Starts a lenient training run snapshot in status draft."""
    return LenientTrainingRunSnapshot(
        code=code,
        label=label,
        version=0,
        active=False,
        archived=False,
        sequence=0,
        tags=[],
        unit="",
        maximum=0.0,
        rate=0.0,
        cost=0.0,
        status=LenientTrainingRunSnapshotStatus.DRAFT,
    )


class LenientTrainingRunSnapshotRule(Protocol):
    """A rule a lenient training run snapshot must pass. Check returns its problems, or none."""

    def check(self, item: LenientTrainingRunSnapshot) -> list[str]: ...


@dataclass
class LenientTrainingRunSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: LenientTrainingRunSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTrainingRunSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: LenientTrainingRunSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTrainingRunSnapshotSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientTrainingRunSnapshot) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LenientTrainingRunSnapshotRequiredLabelRule:
    message: str

    def check(self, item: LenientTrainingRunSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTrainingRunSnapshotValidator:
    """Runs every rule of a lenient training run snapshot."""

    rules: list[LenientTrainingRunSnapshotRule]

    def validate(self, item: LenientTrainingRunSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientTrainingRunSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTrainingRunSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_training_run_snapshot_validator() -> LenientTrainingRunSnapshotValidator:
    return LenientTrainingRunSnapshotValidator(
        rules=[LenientTrainingRunSnapshotCodePrefixRule(prefix="Q"), LenientTrainingRunSnapshotCodeLengthRule(max_length=80), LenientTrainingRunSnapshotSequenceRangeRule(min=64, max=120), LenientTrainingRunSnapshotRequiredLabelRule(message="lenient training run snapshot needs an entry")],
    )


class LenientTrainingRunSnapshotStore(Protocol):
    """Keeps lenient training run snapshots by code."""

    def find(self, code: str) -> LenientTrainingRunSnapshot | None: ...

    def save(self, item: LenientTrainingRunSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTrainingRunSnapshot]: ...


@dataclass
class MemoryLenientTrainingRunSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTrainingRunSnapshot]
    order: list[str]

    def find(self, code: str) -> LenientTrainingRunSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTrainingRunSnapshot) -> None:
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

    def list(self) -> list[LenientTrainingRunSnapshot]:
        out: list[LenientTrainingRunSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_training_run_snapshot_store() -> LenientTrainingRunSnapshotStore:
    return MemoryLenientTrainingRunSnapshotStore(items={}, order=[])


@dataclass
class CachedLenientTrainingRunSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTrainingRunSnapshotStore
    entries: dict[str, LenientTrainingRunSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTrainingRunSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTrainingRunSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTrainingRunSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTrainingRunSnapshot]:
        return self.inner.list()


def new_cached_lenient_training_run_snapshot_store(
    inner: MemoryLenientTrainingRunSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LenientTrainingRunSnapshotStore:
    return CachedLenientTrainingRunSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTrainingRunSnapshotQuery:
    """Selects lenient training run snapshots. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTrainingRunSnapshot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTrainingRunSnapshot]) -> list[LenientTrainingRunSnapshot]:
        matched: list[LenientTrainingRunSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_training_run_snapshots(
    store: LenientTrainingRunSnapshotStore,
    query: LenientTrainingRunSnapshotQuery,
) -> list[LenientTrainingRunSnapshot]:
    return query.apply(store.list())


class LenientTrainingRunSnapshotModifier(Protocol):
    """One step of the lenient training run snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientTrainingRunSnapshot, value: float) -> float: ...


@dataclass
class CapLenientTrainingRunSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientTrainingRunSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientTrainingRunSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientTrainingRunSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientTrainingRunSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientTrainingRunSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientTrainingRunSnapshotSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: LenientTrainingRunSnapshot, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class LenientTrainingRunSnapshotEngine:
    """Runs the lenient training run snapshot steps in order and keeps a trace of each."""

    steps: list[LenientTrainingRunSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientTrainingRunSnapshot) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientTrainingRunSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_training_run_snapshot_engine(flags: Registry) -> LenientTrainingRunSnapshotEngine:
    return LenientTrainingRunSnapshotEngine(
        steps=[CapLenientTrainingRunSnapshotAdjuster(cap=19815.0), MinimumLenientTrainingRunSnapshotAdjuster(minimum=17.4), FlaggedLenientTrainingRunSnapshotAdjuster(flags=flags, flag="lenient-training-run-snapshot-capped", percent=-2.7), LenientTrainingRunSnapshotSequenceOffsetAdjuster(weight=1.49)],
        trace=[],
        floor=2.8,
        ceiling=89708.7,
    )


def merge_lenient_training_run_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_training_run_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63643.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63643.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_lenient_training_run_snapshot_code(code: str) -> str:
    """Puts a lenient training run snapshot code in its canonical LTRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTRS-"):
        return clean
    return f"LTRS-{clean.replace(' ', '-')}"


def probe_lenient_training_run_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-training-run-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
