"""Scheduled steward thresholds: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledStewardThresholdStatus(StrEnum):
    """Where a scheduled steward threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledStewardThreshold:
    """One scheduled steward threshold, with what the planners need to act on it."""

    code: str
    title: str
    null_ratio: float
    currency: str
    created_at: int
    batch_size: int
    status: ScheduledStewardThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStewardThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStewardThresholdStatus) -> bool:
        match self.status:
            case ScheduledStewardThresholdStatus.REQUESTED:
                return next_ == ScheduledStewardThresholdStatus.GRANTED
            case ScheduledStewardThresholdStatus.GRANTED:
                match next_:
                    case ScheduledStewardThresholdStatus.REVOKED:
                        return True
                return False
            case ScheduledStewardThresholdStatus.REVOKED:
                match next_:
                    case ScheduledStewardThresholdStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledStewardThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled steward threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(self.null_ratio * float(self.created_at), 2)

    def copy(self) -> ScheduledStewardThreshold:
        return ScheduledStewardThreshold(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            currency=self.currency,
            created_at=self.created_at,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_steward_threshold(code: str, title: str) -> ScheduledStewardThreshold:
    """Starts a scheduled steward threshold in status requested."""
    return ScheduledStewardThreshold(
        code=code,
        title=title,
        null_ratio=0.0,
        currency="",
        created_at=0,
        batch_size=0,
        status=ScheduledStewardThresholdStatus.REQUESTED,
    )


class ScheduledStewardThresholdRule(Protocol):
    """A rule a scheduled steward threshold must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledStewardThreshold) -> list[str]: ...


@dataclass
class ScheduledStewardThresholdRequiredTitleRule:
    message: str

    def check(self, item: ScheduledStewardThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStewardThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledStewardThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStewardThresholdNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledStewardThreshold) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ScheduledStewardThresholdValidator:
    """Runs every rule of a scheduled steward threshold."""

    rules: list[ScheduledStewardThresholdRule]

    def validate(self, item: ScheduledStewardThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledStewardThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledStewardThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_steward_threshold_validator() -> ScheduledStewardThresholdValidator:
    return ScheduledStewardThresholdValidator(
        rules=[ScheduledStewardThresholdRequiredTitleRule(message="scheduled steward threshold needs this field"), ScheduledStewardThresholdCodeLengthRule(max_length=64), ScheduledStewardThresholdNullRatioRangeRule(min=8.8, max=4175.4)],
    )


class ScheduledStewardThresholdStore(Protocol):
    """Keeps scheduled steward thresholds by code."""

    def find(self, code: str) -> ScheduledStewardThreshold | None: ...

    def save(self, item: ScheduledStewardThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledStewardThreshold]: ...


@dataclass
class MemoryScheduledStewardThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledStewardThreshold]
    order: list[str]

    def find(self, code: str) -> ScheduledStewardThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledStewardThreshold) -> None:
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

    def list(self) -> list[ScheduledStewardThreshold]:
        out: list[ScheduledStewardThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_steward_threshold_store() -> ScheduledStewardThresholdStore:
    return MemoryScheduledStewardThresholdStore(items={}, order=[])


@dataclass
class CachedScheduledStewardThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledStewardThresholdStore
    entries: dict[str, ScheduledStewardThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledStewardThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledStewardThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledStewardThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledStewardThreshold]:
        return self.inner.list()


def new_cached_scheduled_steward_threshold_store(
    inner: MemoryScheduledStewardThresholdStore,
    ttl: int,
    clock: Clock,
) -> ScheduledStewardThresholdStore:
    return CachedScheduledStewardThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledStewardThresholdQuery:
    """Selects scheduled steward thresholds. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledStewardThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledStewardThreshold]) -> list[ScheduledStewardThreshold]:
        matched: list[ScheduledStewardThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_steward_thresholds(
    store: ScheduledStewardThresholdStore,
    query: ScheduledStewardThresholdQuery,
) -> list[ScheduledStewardThreshold]:
    return query.apply(store.list())


class ScheduledStewardThresholdAdjuster(Protocol):
    """One step of the scheduled steward threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledStewardThreshold, value: float) -> float: ...


@dataclass
class ScheduledStewardThresholdNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: ScheduledStewardThreshold, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumScheduledStewardThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledStewardThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledStewardThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledStewardThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleScheduledStewardThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledStewardThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledStewardThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledStewardThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledStewardThresholdEngine:
    """Runs the scheduled steward threshold steps in order and keeps a trace of each."""

    steps: list[ScheduledStewardThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledStewardThreshold) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ScheduledStewardThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_steward_threshold_engine(flags: Registry) -> ScheduledStewardThresholdEngine:
    return ScheduledStewardThresholdEngine(
        steps=[ScheduledStewardThresholdNullRatioOffsetAdjuster(weight=1.95), MinimumScheduledStewardThresholdAdjuster(minimum=11.8), FlaggedScheduledStewardThresholdAdjuster(flags=flags, flag="scheduled-steward-threshold-rolling", percent=5.8), TitleScheduledStewardThresholdAdjuster(factors={"retail": 1.28, "central": 0.74, "west": 0.99}), PercentScheduledStewardThresholdAdjuster(percent=-5.9)],
        trace=[],
        floor=3.6,
        ceiling=47502.0,
    )


@dataclass
class ScheduledStewardThresholdWorkflow:
    """Moves scheduled steward thresholds through their life cycle and keeps a journal of what it did."""

    store: ScheduledStewardThresholdStore
    validator: ScheduledStewardThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledStewardThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled steward threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledStewardThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled steward threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledStewardThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled steward threshold {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_steward_threshold_workflow(
    store: ScheduledStewardThresholdStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledStewardThresholdWorkflow:
    return ScheduledStewardThresholdWorkflow(
        store=store,
        validator=default_scheduled_steward_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_steward_threshold_engine(flags),
    )


def normalize_scheduled_steward_threshold_code(code: str) -> str:
    """Puts a scheduled steward threshold code in its canonical SST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SST-"):
        return clean
    return f"SST-{clean.replace(' ', '-')}"


def scheduled_steward_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
