"""Throttle requests: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleRequestStatus(StrEnum):
    """Where a throttle request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ThrottleRequest:
    """A throttle request. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    minimum: float
    label: str
    owner_id: str
    reviewer: str
    floor_value: float
    created_at: int
    ends_at: int
    status: ThrottleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ThrottleRequestStatus) -> bool:
        match self.status:
            case ThrottleRequestStatus.PLANNED:
                match next_:
                    case ThrottleRequestStatus.COMPLETED | ThrottleRequestStatus.CANCELLED:
                        return True
                return False
            case ThrottleRequestStatus.SCHEDULED:
                return next_ == ThrottleRequestStatus.COMPLETED or next_ == ThrottleRequestStatus.CANCELLED
            case ThrottleRequestStatus.IN_PROGRESS:
                match next_:
                    case ThrottleRequestStatus.COMPLETED | ThrottleRequestStatus.CANCELLED:
                        return True
                return False
            case ThrottleRequestStatus.COMPLETED:
                match next_:
                    case ThrottleRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'throttle request'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.created_at) * self.discount, 2)

    def copy(self) -> ThrottleRequest:
        return ThrottleRequest(
            code=self.code,
            name=self.name,
            discount=self.discount,
            minimum=self.minimum,
            label=self.label,
            owner_id=self.owner_id,
            reviewer=self.reviewer,
            floor_value=self.floor_value,
            created_at=self.created_at,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_throttle_request(code: str, name: str) -> ThrottleRequest:
    """Starts a throttle request in status planned."""
    return ThrottleRequest(
        code=code,
        name=name,
        discount=0.0,
        minimum=0.0,
        label="",
        owner_id="",
        reviewer="",
        floor_value=0.0,
        created_at=0,
        ends_at=0,
        status=ThrottleRequestStatus.PLANNED,
    )


class ThrottleRequestRule(Protocol):
    """A rule a throttle request must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleRequest) -> list[str]: ...


@dataclass
class ThrottleRequestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleRequest) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ThrottleRequestRequiredCodeRule:
    message: str

    def check(self, item: ThrottleRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleRequestLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleRequestOwnerIdLengthRule:
    max_length: int

    def check(self, item: ThrottleRequest) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleRequestValidator:
    """Runs every rule of a throttle request."""

    rules: list[ThrottleRequestRule]

    def validate(self, item: ThrottleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_request_validator() -> ThrottleRequestValidator:
    return ThrottleRequestValidator(
        rules=[ThrottleRequestCreatedAtRangeRule(min=120, max=3600), ThrottleRequestRequiredCodeRule(message="throttle request needs an entry"), ThrottleRequestLabelLengthRule(max_length=64), ThrottleRequestOwnerIdLengthRule(max_length=255)],
    )


class ThrottleRequestStore(Protocol):
    """Keeps throttle requests by code."""

    def find(self, code: str) -> ThrottleRequest | None: ...

    def save(self, item: ThrottleRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleRequest]: ...


@dataclass
class MemoryThrottleRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleRequest]
    order: list[str]

    def find(self, code: str) -> ThrottleRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleRequest) -> None:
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

    def list(self) -> list[ThrottleRequest]:
        out: list[ThrottleRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_request_store() -> ThrottleRequestStore:
    return MemoryThrottleRequestStore(items={}, order=[])


@dataclass
class CachedThrottleRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleRequestStore
    entries: dict[str, ThrottleRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleRequest]:
        return self.inner.list()


def new_cached_throttle_request_store(
    inner: MemoryThrottleRequestStore,
    ttl: int,
    clock: Clock,
) -> ThrottleRequestStore:
    return CachedThrottleRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleRequestQuery:
    """Selects throttle requests. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleRequest]) -> list[ThrottleRequest]:
        matched: list[ThrottleRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_requests(store: ThrottleRequestStore, query: ThrottleRequestQuery) -> list[ThrottleRequest]:
    return query.apply(store.list())


class ThrottleRequestFactor(Protocol):
    """One step of the throttle request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleRequest, value: float) -> float: ...


@dataclass
class RoundingThrottleRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumThrottleRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapThrottleRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentThrottleRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedThrottleRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ThrottleRequestFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ThrottleRequest, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class ThrottleRequestEngine:
    """Runs the throttle request steps in order and keeps a trace of each."""

    steps: list[ThrottleRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ThrottleRequest) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ThrottleRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_throttle_request_engine(flags: Registry) -> ThrottleRequestEngine:
    return ThrottleRequestEngine(
        steps=[RoundingThrottleRequestAdjuster(step=0.5), MinimumThrottleRequestAdjuster(minimum=22.1), CapThrottleRequestAdjuster(cap=13206.0), PercentThrottleRequestAdjuster(percent=14.0), FlaggedThrottleRequestAdjuster(flags=flags, flag="throttle-request-rolling", percent=0.9), ThrottleRequestFloorValueOffsetAdjuster(weight=0.57)],
        trace=[],
        floor=3.3,
        ceiling=61244.9,
    )


@dataclass
class ThrottleRequestDesk:
    """Moves throttle requests through their life cycle and keeps a journal of what it did."""

    store: ThrottleRequestStore
    validator: ThrottleRequestValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle request {code} not found")
        result = self.engine.run(item)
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


def new_throttle_request_desk(store: ThrottleRequestStore, clock: Clock, flags: Registry) -> ThrottleRequestDesk:
    return ThrottleRequestDesk(
        store=store,
        validator=default_throttle_request_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_request_engine(flags),
    )


def probe_throttle_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_throttle_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def throttle_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85337.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85337.0:
            break
        spent += amount
        accepted += 1
    return accepted


def throttle_request_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
