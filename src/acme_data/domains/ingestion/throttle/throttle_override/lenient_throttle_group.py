"""Lenient throttle groups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientThrottleGroupStatus(StrEnum):
    """Where a lenient throttle group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientThrottleGroup:
    """One lenient throttle group, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    row_count: int
    accuracy: float
    starts_at: int
    status: LenientThrottleGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientThrottleGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientThrottleGroupStatus) -> bool:
        match self.status:
            case LenientThrottleGroupStatus.NEW:
                return next_ == LenientThrottleGroupStatus.DONE or next_ == LenientThrottleGroupStatus.FAILED
            case LenientThrottleGroupStatus.QUEUED:
                match next_:
                    case LenientThrottleGroupStatus.FAILED:
                        return True
                return False
            case LenientThrottleGroupStatus.RUNNING:
                match next_:
                    case LenientThrottleGroupStatus.FAILED:
                        return True
                return False
            case LenientThrottleGroupStatus.DONE:
                return next_ == LenientThrottleGroupStatus.FAILED
        return False

    def move_to(self, next_: LenientThrottleGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient throttle group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient throttle group'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) - self.accuracy, 2)

    def copy(self) -> LenientThrottleGroup:
        return LenientThrottleGroup(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            row_count=self.row_count,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_throttle_group(code: str, name: str) -> LenientThrottleGroup:
    """Starts a lenient throttle group in status new."""
    return LenientThrottleGroup(
        code=code,
        name=name,
        external_ref="",
        row_count=0,
        accuracy=0.0,
        starts_at=0,
        status=LenientThrottleGroupStatus.NEW,
    )


class LenientThrottleGroupRule(Protocol):
    """A rule a lenient throttle group must pass. Check returns its problems, or none."""

    def check(self, item: LenientThrottleGroup) -> list[str]: ...


@dataclass
class LenientThrottleGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientThrottleGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class LenientThrottleGroupCodePrefixRule:
    prefix: str

    def check(self, item: LenientThrottleGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientThrottleGroupNameLengthRule:
    max_length: int

    def check(self, item: LenientThrottleGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientThrottleGroupRequiredNameRule:
    message: str

    def check(self, item: LenientThrottleGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientThrottleGroupValidator:
    """Runs every rule of a lenient throttle group."""

    rules: list[LenientThrottleGroupRule]

    def validate(self, item: LenientThrottleGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientThrottleGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientThrottleGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_throttle_group_validator() -> LenientThrottleGroupValidator:
    return LenientThrottleGroupValidator(
        rules=[LenientThrottleGroupAllowedCodeRule(allowed=["default"]), LenientThrottleGroupCodePrefixRule(prefix="X"), LenientThrottleGroupNameLengthRule(max_length=32), LenientThrottleGroupRequiredNameRule(message="lenient throttle group needs a value")],
    )


class LenientThrottleGroupStore(Protocol):
    """Keeps lenient throttle groups by code."""

    def find(self, code: str) -> LenientThrottleGroup | None: ...

    def save(self, item: LenientThrottleGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientThrottleGroup]: ...


@dataclass
class MemoryLenientThrottleGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientThrottleGroup]
    order: list[str]

    def find(self, code: str) -> LenientThrottleGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientThrottleGroup) -> None:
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

    def list(self) -> list[LenientThrottleGroup]:
        out: list[LenientThrottleGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_throttle_group_store() -> LenientThrottleGroupStore:
    return MemoryLenientThrottleGroupStore(items={}, order=[])


@dataclass
class CachedLenientThrottleGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientThrottleGroupStore
    entries: dict[str, LenientThrottleGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientThrottleGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientThrottleGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientThrottleGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientThrottleGroup]:
        return self.inner.list()


def new_cached_lenient_throttle_group_store(
    inner: MemoryLenientThrottleGroupStore,
    ttl: int,
    clock: Clock,
) -> LenientThrottleGroupStore:
    return CachedLenientThrottleGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientThrottleGroupQuery:
    """Selects lenient throttle groups. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientThrottleGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientThrottleGroup]) -> list[LenientThrottleGroup]:
        matched: list[LenientThrottleGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_throttle_groups(
    store: LenientThrottleGroupStore,
    query: LenientThrottleGroupQuery,
) -> list[LenientThrottleGroup]:
    return query.apply(store.list())


class LenientThrottleGroupStep(Protocol):
    """One step of the lenient throttle group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientThrottleGroup, value: float) -> float: ...


@dataclass
class LenientThrottleGroupAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: LenientThrottleGroup, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapLenientThrottleGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientThrottleGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientThrottleGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientThrottleGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientThrottleGroupEngine:
    """Runs the lenient throttle group steps in order and keeps a trace of each."""

    steps: list[LenientThrottleGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientThrottleGroup) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LenientThrottleGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_throttle_group_engine() -> LenientThrottleGroupEngine:
    return LenientThrottleGroupEngine(
        steps=[LenientThrottleGroupAccuracyOffsetAdjuster(weight=1.54), CapLenientThrottleGroupAdjuster(cap=4540.0), RoundingLenientThrottleGroupAdjuster(step=1.0)],
        trace=[],
        floor=3.5,
        ceiling=75747.5,
    )


def normalize_lenient_throttle_group_code(code: str) -> str:
    """Puts a lenient throttle group code in its canonical LTG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTG-"):
        return clean
    return f"LTG-{clean.replace(' ', '-')}"


def classify_lenient_throttle_group(score: float) -> str:
    """Names the band a lenient throttle group score falls in."""
    if score < 40.7:
        return "ok"
    if score < 82.1:
        return "minimal"
    return "elevated"


def probe_lenient_throttle_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-throttle-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
