"""Measure checkpoints: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MeasureCheckpointStatus(StrEnum):
    """Where a measure checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MeasureCheckpoint:
    """A measure checkpoint as the measure team keeps it."""

    code: str
    name: str
    notes: str
    quantity: int
    locale: str
    limit: int
    owner_id: str
    batch_size: int
    bytes_scanned: int
    status: MeasureCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MeasureCheckpointStatus) -> bool:
        match self.status:
            case MeasureCheckpointStatus.PROPOSED:
                return next_ == MeasureCheckpointStatus.WITHDRAWN
            case MeasureCheckpointStatus.APPROVED:
                match next_:
                    case MeasureCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case MeasureCheckpointStatus.REJECTED:
                match next_:
                    case MeasureCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.quantity) + float(self.batch_size), 2)

    def copy(self) -> MeasureCheckpoint:
        return MeasureCheckpoint(
            code=self.code,
            name=self.name,
            notes=self.notes,
            quantity=self.quantity,
            locale=self.locale,
            limit=self.limit,
            owner_id=self.owner_id,
            batch_size=self.batch_size,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_measure_checkpoint(code: str, name: str) -> MeasureCheckpoint:
    """Starts a measure checkpoint in status proposed."""
    return MeasureCheckpoint(
        code=code,
        name=name,
        notes="",
        quantity=0,
        locale="",
        limit=0,
        owner_id="",
        batch_size=0,
        bytes_scanned=0,
        status=MeasureCheckpointStatus.PROPOSED,
    )


class MeasureCheckpointRule(Protocol):
    """A rule a measure checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: MeasureCheckpoint) -> list[str]: ...


@dataclass
class MeasureCheckpointRequiredNotesRule:
    message: str

    def check(self, item: MeasureCheckpoint) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: MeasureCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureCheckpointBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: MeasureCheckpoint) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureCheckpointBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: MeasureCheckpoint) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class MeasureCheckpointRequiredCodeRule:
    message: str

    def check(self, item: MeasureCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureCheckpointValidator:
    """Runs every rule of a measure checkpoint."""

    rules: list[MeasureCheckpointRule]

    def validate(self, item: MeasureCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_checkpoint_validator() -> MeasureCheckpointValidator:
    return MeasureCheckpointValidator(
        rules=[MeasureCheckpointRequiredNotesRule(message="measure checkpoint needs a value"), MeasureCheckpointCodeLengthRule(max_length=64), MeasureCheckpointBytesScannedRangeRule(min=255, max=3600), MeasureCheckpointBatchSizeRangeRule(min=3600, max=3600), MeasureCheckpointRequiredCodeRule(message="measure checkpoint needs a value")],
    )


class MeasureCheckpointStore(Protocol):
    """Keeps measure checkpoints by code."""

    def find(self, code: str) -> MeasureCheckpoint | None: ...

    def save(self, item: MeasureCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureCheckpoint]: ...


@dataclass
class MemoryMeasureCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureCheckpoint]
    order: list[str]

    def find(self, code: str) -> MeasureCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureCheckpoint) -> None:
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

    def list(self) -> list[MeasureCheckpoint]:
        out: list[MeasureCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_checkpoint_store() -> MeasureCheckpointStore:
    return MemoryMeasureCheckpointStore(items={}, order=[])


@dataclass
class CachedMeasureCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureCheckpointStore
    entries: dict[str, MeasureCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureCheckpoint]:
        return self.inner.list()


def new_cached_measure_checkpoint_store(
    inner: MemoryMeasureCheckpointStore,
    ttl: int,
    clock: Clock,
) -> MeasureCheckpointStore:
    return CachedMeasureCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureCheckpointQuery:
    """Selects measure checkpoints. Empty fields match all."""

    locale: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureCheckpoint]) -> list[MeasureCheckpoint]:
        matched: list[MeasureCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_checkpoints(
    store: MeasureCheckpointStore,
    query: MeasureCheckpointQuery,
) -> list[MeasureCheckpoint]:
    return query.apply(store.list())


class MeasureCheckpointAdjuster(Protocol):
    """One step of the measure checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureCheckpoint, value: float) -> float: ...


@dataclass
class MinimumMeasureCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMeasureCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MeasureCheckpointBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: MeasureCheckpoint, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PercentMeasureCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleMeasureCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: MeasureCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMeasureCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MeasureCheckpointEngine:
    """Runs the measure checkpoint steps in order and keeps a trace of each."""

    steps: list[MeasureCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureCheckpoint) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_checkpoint_engine(flags: Registry) -> MeasureCheckpointEngine:
    return MeasureCheckpointEngine(
        steps=[MinimumMeasureCheckpointAdjuster(minimum=31.4), FlaggedMeasureCheckpointAdjuster(flags=flags, flag="measure-checkpoint-primary", percent=9.6), MeasureCheckpointBytesScannedOffsetAdjuster(weight=1.99), PercentMeasureCheckpointAdjuster(percent=-16.3), LocaleMeasureCheckpointAdjuster(factors={"retail": 0.97, "north": 1.09, "central": 1.0}), TieredMeasureCheckpointAdjuster(bounds=[2996.0, 5185.0, 7153.0, 7472.0], rates=[0.85, 1.06, 0.93, 1.15])],
        trace=[],
        floor=4.2,
        ceiling=37402.3,
    )


@dataclass
class MeasureCheckpointDesk:
    """Moves measure checkpoints through their life cycle and keeps a journal of what it did."""

    store: MeasureCheckpointStore
    validator: MeasureCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: MeasureCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureCheckpointStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureCheckpointStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure checkpoint {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_measure_checkpoint_desk(
    store: MeasureCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> MeasureCheckpointDesk:
    return MeasureCheckpointDesk(
        store=store,
        validator=default_measure_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_checkpoint_engine(flags),
    )


def measure_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def measure_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_measure_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
