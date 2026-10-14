"""Regional sync run assignments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalSyncRunAssignmentStatus(StrEnum):
    """Where a regional sync run assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalSyncRunAssignment:
    """The record of a regional sync run assignment and its current status."""

    code: str
    name: str
    dataset_id: str
    currency: str
    cost: float
    channel: str
    threshold: float
    status: RegionalSyncRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSyncRunAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalSyncRunAssignmentStatus) -> bool:
        match self.status:
            case RegionalSyncRunAssignmentStatus.NEW:
                match next_:
                    case RegionalSyncRunAssignmentStatus.RUNNING | RegionalSyncRunAssignmentStatus.FAILED:
                        return True
                return False
            case RegionalSyncRunAssignmentStatus.QUEUED:
                match next_:
                    case RegionalSyncRunAssignmentStatus.DONE:
                        return True
                return False
            case RegionalSyncRunAssignmentStatus.RUNNING:
                return next_ == RegionalSyncRunAssignmentStatus.DONE
            case RegionalSyncRunAssignmentStatus.DONE:
                match next_:
                    case RegionalSyncRunAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalSyncRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional sync run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(self.threshold + self.cost, 2)

    def copy(self) -> RegionalSyncRunAssignment:
        return RegionalSyncRunAssignment(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            currency=self.currency,
            cost=self.cost,
            channel=self.channel,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_sync_run_assignment(code: str, name: str) -> RegionalSyncRunAssignment:
    """Starts a regional sync run assignment in status new."""
    return RegionalSyncRunAssignment(
        code=code,
        name=name,
        dataset_id="",
        currency="",
        cost=0.0,
        channel="",
        threshold=0.0,
        status=RegionalSyncRunAssignmentStatus.NEW,
    )


class RegionalSyncRunAssignmentRule(Protocol):
    """A rule a regional sync run assignment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSyncRunAssignment) -> list[str]: ...


@dataclass
class RegionalSyncRunAssignmentDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalSyncRunAssignment) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSyncRunAssignmentRequiredCodeRule:
    message: str

    def check(self, item: RegionalSyncRunAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSyncRunAssignmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalSyncRunAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class RegionalSyncRunAssignmentValidator:
    """Runs every rule of a regional sync run assignment."""

    rules: list[RegionalSyncRunAssignmentRule]

    def validate(self, item: RegionalSyncRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalSyncRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSyncRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_sync_run_assignment_validator() -> RegionalSyncRunAssignmentValidator:
    return RegionalSyncRunAssignmentValidator(
        rules=[RegionalSyncRunAssignmentDatasetIdLengthRule(max_length=16), RegionalSyncRunAssignmentRequiredCodeRule(message="regional sync run assignment needs a value"), RegionalSyncRunAssignmentAllowedNameRule(allowed=["legacy"])],
    )


class RegionalSyncRunAssignmentStore(Protocol):
    """Keeps regional sync run assignments by code."""

    def find(self, code: str) -> RegionalSyncRunAssignment | None: ...

    def save(self, item: RegionalSyncRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSyncRunAssignment]: ...


@dataclass
class MemoryRegionalSyncRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSyncRunAssignment]
    order: list[str]

    def find(self, code: str) -> RegionalSyncRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSyncRunAssignment) -> None:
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

    def list(self) -> list[RegionalSyncRunAssignment]:
        out: list[RegionalSyncRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_sync_run_assignment_store() -> RegionalSyncRunAssignmentStore:
    return MemoryRegionalSyncRunAssignmentStore(items={}, order=[])


@dataclass
class CachedRegionalSyncRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSyncRunAssignmentStore
    entries: dict[str, RegionalSyncRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSyncRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSyncRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSyncRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSyncRunAssignment]:
        return self.inner.list()


def new_cached_regional_sync_run_assignment_store(
    inner: MemoryRegionalSyncRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalSyncRunAssignmentStore:
    return CachedRegionalSyncRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSyncRunAssignmentQuery:
    """Selects regional sync run assignments. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSyncRunAssignment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSyncRunAssignment]) -> list[RegionalSyncRunAssignment]:
        matched: list[RegionalSyncRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_sync_run_assignments(
    store: RegionalSyncRunAssignmentStore,
    query: RegionalSyncRunAssignmentQuery,
) -> list[RegionalSyncRunAssignment]:
    return query.apply(store.list())


class RegionalSyncRunAssignmentFactor(Protocol):
    """One step of the regional sync run assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSyncRunAssignment, value: float) -> float: ...


@dataclass
class RegionalSyncRunAssignmentThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: RegionalSyncRunAssignment, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RoundingRegionalSyncRunAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSyncRunAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalSyncRunAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalSyncRunAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalSyncRunAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalSyncRunAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalSyncRunAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalSyncRunAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalSyncRunAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalSyncRunAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalSyncRunAssignmentEngine:
    """Runs the regional sync run assignment steps in order and keeps a trace of each."""

    steps: list[RegionalSyncRunAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalSyncRunAssignment) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[RegionalSyncRunAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_sync_run_assignment_engine(flags: Registry) -> RegionalSyncRunAssignmentEngine:
    return RegionalSyncRunAssignmentEngine(
        steps=[RegionalSyncRunAssignmentThresholdOffsetAdjuster(weight=1.2), RoundingRegionalSyncRunAssignmentAdjuster(step=0.5), CapRegionalSyncRunAssignmentAdjuster(cap=48037.0), TieredRegionalSyncRunAssignmentAdjuster(bounds=[1065.0, 1334.0, 7430.0], rates=[1.1, 1.18, 0.94]), FlaggedRegionalSyncRunAssignmentAdjuster(flags=flags, flag="regional-sync-run-assignment-fallback", percent=-1.3), MinimumRegionalSyncRunAssignmentAdjuster(minimum=18.9)],
        trace=[],
        floor=1.1,
        ceiling=42045.6,
    )


def regional_sync_run_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_sync_run_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-sync-run-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_sync_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52358.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52358.0:
            break
        spent += amount
        accepted += 1
    return accepted
