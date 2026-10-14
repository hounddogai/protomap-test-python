"""Replay batches: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ReplayBatchStatus(StrEnum):
    """Where a replay batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ReplayBatch:
    """A replay batch as the replay team keeps it."""

    code: str
    label: str
    phone: str
    title: str
    watermark: int
    status: ReplayBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ReplayBatchStatus) -> bool:
        match self.status:
            case ReplayBatchStatus.OPEN:
                match next_:
                    case ReplayBatchStatus.IN_REVIEW:
                        return True
                return False
            case ReplayBatchStatus.IN_REVIEW:
                match next_:
                    case ReplayBatchStatus.ARCHIVED:
                        return True
                return False
            case ReplayBatchStatus.RESOLVED:
                match next_:
                    case ReplayBatchStatus.REOPENED | ReplayBatchStatus.ARCHIVED:
                        return True
                return False
            case ReplayBatchStatus.REOPENED:
                match next_:
                    case ReplayBatchStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> ReplayBatch:
        return ReplayBatch(
            code=self.code,
            label=self.label,
            phone=self.phone,
            title=self.title,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_replay_batch(code: str, label: str) -> ReplayBatch:
    """Starts a replay batch in status open."""
    return ReplayBatch(code=code, label=label, phone="", title="", watermark=0, status=ReplayBatchStatus.OPEN)


class ReplayBatchRule(Protocol):
    """A rule a replay batch must pass. Check returns its problems, or none."""

    def check(self, item: ReplayBatch) -> list[str]: ...


@dataclass
class ReplayBatchRequiredPhoneRule:
    message: str

    def check(self, item: ReplayBatch) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayBatchRequiredCodeRule:
    message: str

    def check(self, item: ReplayBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayBatchPhoneLengthRule:
    max_length: int

    def check(self, item: ReplayBatch) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayBatchRequiredLabelRule:
    message: str

    def check(self, item: ReplayBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayBatchAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: ReplayBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is not allowed"]
        return []


@dataclass
class ReplayBatchWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ReplayBatch) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ReplayBatchValidator:
    """Runs every rule of a replay batch."""

    rules: list[ReplayBatchRule]

    def validate(self, item: ReplayBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_batch_validator() -> ReplayBatchValidator:
    return ReplayBatchValidator(
        rules=[ReplayBatchRequiredPhoneRule(message="replay batch needs an entry"), ReplayBatchRequiredCodeRule(message="replay batch needs this field"), ReplayBatchPhoneLengthRule(max_length=1000), ReplayBatchRequiredLabelRule(message="replay batch needs an entry"), ReplayBatchAllowedPhoneRule(allowed=["seasonal", "legacy"]), ReplayBatchWatermarkRangeRule(min=32, max=32)],
    )


class ReplayBatchStore(Protocol):
    """Keeps replay batches by code."""

    def find(self, code: str) -> ReplayBatch | None: ...

    def save(self, item: ReplayBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayBatch]: ...


@dataclass
class MemoryReplayBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayBatch]
    order: list[str]

    def find(self, code: str) -> ReplayBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayBatch) -> None:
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

    def list(self) -> list[ReplayBatch]:
        out: list[ReplayBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_batch_store() -> ReplayBatchStore:
    return MemoryReplayBatchStore(items={}, order=[])


@dataclass
class CachedReplayBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayBatchStore
    entries: dict[str, ReplayBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayBatch]:
        return self.inner.list()


def new_cached_replay_batch_store(inner: MemoryReplayBatchStore, ttl: int, clock: Clock) -> ReplayBatchStore:
    return CachedReplayBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayBatchQuery:
    """Selects replay batches. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayBatch]) -> list[ReplayBatch]:
        matched: list[ReplayBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_batches(store: ReplayBatchStore, query: ReplayBatchQuery) -> list[ReplayBatch]:
    return query.apply(store.list())


class ReplayBatchAdjuster(Protocol):
    """One step of the replay batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayBatch, value: float) -> float: ...


@dataclass
class RoundingReplayBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapReplayBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedReplayBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredReplayBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumReplayBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentReplayBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayBatchEngine:
    """Runs the replay batch steps in order and keeps a trace of each."""

    steps: list[ReplayBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayBatch) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_batch_engine(flags: Registry) -> ReplayBatchEngine:
    return ReplayBatchEngine(
        steps=[RoundingReplayBatchAdjuster(step=0.1), CapReplayBatchAdjuster(cap=18056.0), FlaggedReplayBatchAdjuster(flags=flags, flag="replay-batch-rolling", percent=-0.7), TieredReplayBatchAdjuster(bounds=[468.0, 8896.0, 9106.0], rates=[0.83, 1.1, 1.09]), MinimumReplayBatchAdjuster(minimum=25.2), PercentReplayBatchAdjuster(percent=-17.5)],
        trace=[],
        floor=3.0,
        ceiling=49303.3,
    )


@dataclass
class ReplayBatchWorkflow:
    """Moves replay batches through their life cycle and keeps a journal of what it did."""

    store: ReplayBatchStore
    validator: ReplayBatchValidator
    clock: Clock
    journal: list[str]
    engine: ReplayBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay batch {code} not found")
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


def new_replay_batch_workflow(store: ReplayBatchStore, clock: Clock, flags: Registry) -> ReplayBatchWorkflow:
    return ReplayBatchWorkflow(
        store=store,
        validator=default_replay_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_batch_engine(flags),
    )


def probe_replay_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def replay_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_replay_batch(score: float) -> str:
    """Names the band a replay batch score falls in."""
    if score < 41.1:
        return "minimal"
    if score < 48.9:
        return "ok"
    if score < 56.5:
        return "medium"
    if score < 95.4:
        return "high"
    return "critical"
