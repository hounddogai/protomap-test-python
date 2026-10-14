"""Dead letter schedules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class DeadLetterScheduleStatus(StrEnum):
    """Where a dead letter schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeadLetterSchedule:
    """The record of a dead letter schedule and its current status."""

    code: str
    title: str
    feature_name: str
    expires_at: int
    attributes: dict[str, str]
    created_at: int
    revision: int
    status: DeadLetterScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterScheduleStatus) -> bool:
        match self.status:
            case DeadLetterScheduleStatus.IDLE:
                match next_:
                    case DeadLetterScheduleStatus.WARMING | DeadLetterScheduleStatus.READY:
                        return True
                return False
            case DeadLetterScheduleStatus.WARMING:
                match next_:
                    case DeadLetterScheduleStatus.DRAINING:
                        return True
                return False
            case DeadLetterScheduleStatus.READY:
                return next_ == DeadLetterScheduleStatus.DRAINING or next_ == DeadLetterScheduleStatus.STOPPED
            case DeadLetterScheduleStatus.DRAINING:
                match next_:
                    case DeadLetterScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.created_at) + float(self.revision), 2)

    def copy(self) -> DeadLetterSchedule:
        return DeadLetterSchedule(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            attributes=self.attributes,
            created_at=self.created_at,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_schedule(code: str, title: str) -> DeadLetterSchedule:
    """Starts a dead letter schedule in status idle."""
    return DeadLetterSchedule(
        code=code,
        title=title,
        feature_name="",
        expires_at=0,
        attributes={},
        created_at=0,
        revision=0,
        status=DeadLetterScheduleStatus.IDLE,
    )


class DeadLetterScheduleRule(Protocol):
    """A rule a dead letter schedule must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterSchedule) -> list[str]: ...


@dataclass
class DeadLetterScheduleCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterScheduleRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterScheduleRequiredFeatureNameRule:
    message: str

    def check(self, item: DeadLetterSchedule) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterScheduleFeatureNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterSchedule) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterScheduleValidator:
    """Runs every rule of a dead letter schedule."""

    rules: list[DeadLetterScheduleRule]

    def validate(self, item: DeadLetterSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_schedule_validator() -> DeadLetterScheduleValidator:
    return DeadLetterScheduleValidator(
        rules=[DeadLetterScheduleCodeLengthRule(max_length=1000), DeadLetterScheduleRequiredCodeRule(message="dead letter schedule needs a value"), DeadLetterScheduleRequiredFeatureNameRule(message="dead letter schedule needs a value"), DeadLetterScheduleFeatureNameLengthRule(max_length=32)],
    )


class DeadLetterScheduleStore(Protocol):
    """Keeps dead letter schedules by code."""

    def find(self, code: str) -> DeadLetterSchedule | None: ...

    def save(self, item: DeadLetterSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterSchedule]: ...


@dataclass
class MemoryDeadLetterScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterSchedule]
    order: list[str]

    def find(self, code: str) -> DeadLetterSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterSchedule) -> None:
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

    def list(self) -> list[DeadLetterSchedule]:
        out: list[DeadLetterSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_schedule_store() -> DeadLetterScheduleStore:
    return MemoryDeadLetterScheduleStore(items={}, order=[])


@dataclass
class CachedDeadLetterScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterScheduleStore
    entries: dict[str, DeadLetterSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterSchedule]:
        return self.inner.list()


def new_cached_dead_letter_schedule_store(
    inner: MemoryDeadLetterScheduleStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterScheduleStore:
    return CachedDeadLetterScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterScheduleQuery:
    """Selects dead letter schedules. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterSchedule]) -> list[DeadLetterSchedule]:
        matched: list[DeadLetterSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_schedules(
    store: DeadLetterScheduleStore,
    query: DeadLetterScheduleQuery,
) -> list[DeadLetterSchedule]:
    return query.apply(store.list())


class DeadLetterScheduleAdjuster(Protocol):
    """One step of the dead letter schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterSchedule, value: float) -> float: ...


@dataclass
class PercentDeadLetterScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDeadLetterScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDeadLetterScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterScheduleRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: DeadLetterSchedule, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class DeadLetterScheduleEngine:
    """Runs the dead letter schedule steps in order and keeps a trace of each."""

    steps: list[DeadLetterScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeadLetterSchedule) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[DeadLetterSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dead_letter_schedule_engine(flags: Registry) -> DeadLetterScheduleEngine:
    return DeadLetterScheduleEngine(
        steps=[PercentDeadLetterScheduleAdjuster(percent=-9.9), MinimumDeadLetterScheduleAdjuster(minimum=25.7), FlaggedDeadLetterScheduleAdjuster(flags=flags, flag="dead-letter-schedule-fallback", percent=1.0), DeadLetterScheduleRevisionOffsetAdjuster(weight=0.37)],
        trace=[],
        floor=3.4,
        ceiling=78407.2,
    )


@dataclass
class DeadLetterScheduleWorkflow:
    """Moves dead letter schedules through their life cycle and keeps a journal of what it did."""

    store: DeadLetterScheduleStore
    validator: DeadLetterScheduleValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterScheduleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterScheduleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter schedule {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_dead_letter_schedule_workflow(
    store: DeadLetterScheduleStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterScheduleWorkflow:
    return DeadLetterScheduleWorkflow(
        store=store,
        validator=default_dead_letter_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_schedule_engine(flags),
    )


def dead_letter_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_dead_letter_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
