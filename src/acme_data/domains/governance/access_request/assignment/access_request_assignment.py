"""Access request assignments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class AccessRequestAssignmentStatus(StrEnum):
    """Where a access request assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AccessRequestAssignment:
    """A access request assignment. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    external_ref: str
    source: str
    status: AccessRequestAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestAssignmentStatus) -> bool:
        match self.status:
            case AccessRequestAssignmentStatus.NEW:
                return next_ == AccessRequestAssignmentStatus.RUNNING or next_ == AccessRequestAssignmentStatus.DONE
            case AccessRequestAssignmentStatus.QUEUED:
                match next_:
                    case AccessRequestAssignmentStatus.RUNNING | AccessRequestAssignmentStatus.FAILED:
                        return True
                return False
            case AccessRequestAssignmentStatus.RUNNING:
                return next_ == AccessRequestAssignmentStatus.DONE or next_ == AccessRequestAssignmentStatus.FAILED
            case AccessRequestAssignmentStatus.DONE:
                match next_:
                    case AccessRequestAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'access request assignment'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> AccessRequestAssignment:
        return AccessRequestAssignment(
            code=self.code,
            title=self.title,
            weight=self.weight,
            external_ref=self.external_ref,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_access_request_assignment(code: str, title: str) -> AccessRequestAssignment:
    """Starts a access request assignment in status new."""
    return AccessRequestAssignment(
        code=code,
        title=title,
        weight=0.0,
        external_ref="",
        source="",
        status=AccessRequestAssignmentStatus.NEW,
    )


class AccessRequestAssignmentRule(Protocol):
    """A rule a access request assignment must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestAssignment) -> list[str]: ...


@dataclass
class AccessRequestAssignmentRequiredSourceRule:
    message: str

    def check(self, item: AccessRequestAssignment) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestAssignmentSourceLengthRule:
    max_length: int

    def check(self, item: AccessRequestAssignment) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestAssignmentRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestAssignmentWeightRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestAssignment) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestAssignmentValidator:
    """Runs every rule of a access request assignment."""

    rules: list[AccessRequestAssignmentRule]

    def validate(self, item: AccessRequestAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_assignment_validator() -> AccessRequestAssignmentValidator:
    return AccessRequestAssignmentValidator(
        rules=[AccessRequestAssignmentRequiredSourceRule(message="access request assignment needs an entry"), AccessRequestAssignmentSourceLengthRule(max_length=1000), AccessRequestAssignmentRequiredCodeRule(message="access request assignment needs a value"), AccessRequestAssignmentCodePrefixRule(prefix="Q"), AccessRequestAssignmentWeightRangeRule(min=7.3, max=234.4)],
    )


class AccessRequestAssignmentStore(Protocol):
    """Keeps access request assignments by code."""

    def find(self, code: str) -> AccessRequestAssignment | None: ...

    def save(self, item: AccessRequestAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestAssignment]: ...


@dataclass
class MemoryAccessRequestAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestAssignment]
    order: list[str]

    def find(self, code: str) -> AccessRequestAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestAssignment) -> None:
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

    def list(self) -> list[AccessRequestAssignment]:
        out: list[AccessRequestAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_assignment_store() -> AccessRequestAssignmentStore:
    return MemoryAccessRequestAssignmentStore(items={}, order=[])


@dataclass
class CachedAccessRequestAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestAssignmentStore
    entries: dict[str, AccessRequestAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestAssignment]:
        return self.inner.list()


def new_cached_access_request_assignment_store(
    inner: MemoryAccessRequestAssignmentStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestAssignmentStore:
    return CachedAccessRequestAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestAssignmentQuery:
    """Selects access request assignments. Empty fields match all."""

    source: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestAssignment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestAssignment]) -> list[AccessRequestAssignment]:
        matched: list[AccessRequestAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_assignments(
    store: AccessRequestAssignmentStore,
    query: AccessRequestAssignmentQuery,
) -> list[AccessRequestAssignment]:
    return query.apply(store.list())


class AccessRequestAssignmentAdjuster(Protocol):
    """One step of the access request assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestAssignment, value: float) -> float: ...


@dataclass
class FlaggedAccessRequestAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAccessRequestAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAccessRequestAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AccessRequestAssignmentWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: AccessRequestAssignment, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class SourceAccessRequestAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AccessRequestAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAccessRequestAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AccessRequestAssignmentEngine:
    """Runs the access request assignment steps in order and keeps a trace of each."""

    steps: list[AccessRequestAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestAssignment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_assignment_engine(flags: Registry) -> AccessRequestAssignmentEngine:
    return AccessRequestAssignmentEngine(
        steps=[FlaggedAccessRequestAssignmentAdjuster(flags=flags, flag="access-request-assignment-manual", percent=-8.8), CapAccessRequestAssignmentAdjuster(cap=44484.0), TieredAccessRequestAssignmentAdjuster(bounds=[3614.0, 7002.0], rates=[0.85, 1.03]), AccessRequestAssignmentWeightOffsetAdjuster(weight=1.77), SourceAccessRequestAssignmentAdjuster(factors={"central": 0.71, "north": 0.93}), MinimumAccessRequestAssignmentAdjuster(minimum=34.4)],
        trace=[],
        floor=4.1,
        ceiling=8827.9,
    )


@dataclass
class AccessRequestAssignmentDesk:
    """Moves access request assignments through their life cycle and keeps a journal of what it did."""

    store: AccessRequestAssignmentStore
    validator: AccessRequestAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestAssignmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestAssignmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request assignment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_access_request_assignment_desk(
    store: AccessRequestAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestAssignmentDesk:
    return AccessRequestAssignmentDesk(
        store=store,
        validator=default_access_request_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_assignment_engine(flags),
    )


def merge_access_request_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def access_request_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
