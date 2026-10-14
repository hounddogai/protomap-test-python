"""Check run checkpoints: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CheckRunCheckpointStatus(StrEnum):
    """Where a check run checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CheckRunCheckpoint:
    """The record of a check run checkpoint and its current status."""

    code: str
    name: str
    model_id: str
    attributes: dict[str, str]
    window_days: int
    segment: str
    status: CheckRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CheckRunCheckpointStatus) -> bool:
        match self.status:
            case CheckRunCheckpointStatus.DRAFT:
                return next_ == CheckRunCheckpointStatus.PENDING or next_ == CheckRunCheckpointStatus.ACTIVE
            case CheckRunCheckpointStatus.PENDING:
                match next_:
                    case CheckRunCheckpointStatus.ACTIVE | CheckRunCheckpointStatus.CLOSED:
                        return True
                return False
            case CheckRunCheckpointStatus.ACTIVE:
                return next_ == CheckRunCheckpointStatus.SUSPENDED
            case CheckRunCheckpointStatus.SUSPENDED:
                return next_ == CheckRunCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: CheckRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'check run checkpoint'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> CheckRunCheckpoint:
        return CheckRunCheckpoint(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            attributes=self.attributes,
            window_days=self.window_days,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_check_run_checkpoint(code: str, name: str) -> CheckRunCheckpoint:
    """Starts a check run checkpoint in status draft."""
    return CheckRunCheckpoint(
        code=code,
        name=name,
        model_id="",
        attributes={},
        window_days=0,
        segment="",
        status=CheckRunCheckpointStatus.DRAFT,
    )


class CheckRunCheckpointRule(Protocol):
    """A rule a check run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunCheckpoint) -> list[str]: ...


@dataclass
class CheckRunCheckpointSegmentLengthRule:
    max_length: int

    def check(self, item: CheckRunCheckpoint) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunCheckpointModelIdLengthRule:
    max_length: int

    def check(self, item: CheckRunCheckpoint) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunCheckpointWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunCheckpoint) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class CheckRunCheckpointRequiredNameRule:
    message: str

    def check(self, item: CheckRunCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunCheckpointValidator:
    """Runs every rule of a check run checkpoint."""

    rules: list[CheckRunCheckpointRule]

    def validate(self, item: CheckRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_checkpoint_validator() -> CheckRunCheckpointValidator:
    return CheckRunCheckpointValidator(
        rules=[CheckRunCheckpointSegmentLengthRule(max_length=16), CheckRunCheckpointCodeLengthRule(max_length=3600), CheckRunCheckpointModelIdLengthRule(max_length=86400), CheckRunCheckpointWindowDaysRangeRule(min=16, max=64), CheckRunCheckpointRequiredNameRule(message="check run checkpoint needs an entry")],
    )


class CheckRunCheckpointStore(Protocol):
    """Keeps check run checkpoints by code."""

    def find(self, code: str) -> CheckRunCheckpoint | None: ...

    def save(self, item: CheckRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunCheckpoint]: ...


@dataclass
class MemoryCheckRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> CheckRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunCheckpoint) -> None:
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

    def list(self) -> list[CheckRunCheckpoint]:
        out: list[CheckRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_checkpoint_store() -> CheckRunCheckpointStore:
    return MemoryCheckRunCheckpointStore(items={}, order=[])


@dataclass
class CachedCheckRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunCheckpointStore
    entries: dict[str, CheckRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunCheckpoint]:
        return self.inner.list()


def new_cached_check_run_checkpoint_store(
    inner: MemoryCheckRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CheckRunCheckpointStore:
    return CachedCheckRunCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CheckRunCheckpointQuery:
    """Selects check run checkpoints. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunCheckpoint) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunCheckpoint]) -> list[CheckRunCheckpoint]:
        matched: list[CheckRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_checkpoints(
    store: CheckRunCheckpointStore,
    query: CheckRunCheckpointQuery,
) -> list[CheckRunCheckpoint]:
    return query.apply(store.list())


class CheckRunCheckpointStep(Protocol):
    """One step of the check run checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunCheckpoint, value: float) -> float: ...


@dataclass
class MinimumCheckRunCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CheckRunCheckpointWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: CheckRunCheckpoint, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RoundingCheckRunCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CheckRunCheckpointEngine:
    """Runs the check run checkpoint steps in order and keeps a trace of each."""

    steps: list[CheckRunCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CheckRunCheckpoint) -> float:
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

    def evaluate_all(self, items: list[CheckRunCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_check_run_checkpoint_engine() -> CheckRunCheckpointEngine:
    return CheckRunCheckpointEngine(
        steps=[MinimumCheckRunCheckpointAdjuster(minimum=7.8), CheckRunCheckpointWindowDaysOffsetAdjuster(weight=0.72), RoundingCheckRunCheckpointAdjuster(step=0.1)],
        trace=[],
        floor=0.5,
        ceiling=13380.8,
    )


def check_run_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def check_run_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def check_run_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_check_run_checkpoint(score: float) -> str:
    """Names the band a check run checkpoint score falls in."""
    if score < 30.0:
        return "medium"
    if score < 66.5:
        return "minimal"
    if score < 68.9:
        return "critical"
    if score < 87.9:
        return "low"
    return "ok"
