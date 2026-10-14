"""Deployment allocations: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeploymentAllocationStatus(StrEnum):
    """Where a deployment allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentAllocation:
    """One deployment allocation, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    country: str
    attributes: dict[str, str]
    ceiling: float
    owner_team: str
    floor_value: float
    column: str
    rate: float
    version: int
    status: DeploymentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentAllocationStatus) -> bool:
        match self.status:
            case DeploymentAllocationStatus.PLANNED:
                return next_ == DeploymentAllocationStatus.IN_PROGRESS
            case DeploymentAllocationStatus.SCHEDULED:
                match next_:
                    case DeploymentAllocationStatus.IN_PROGRESS | DeploymentAllocationStatus.CANCELLED:
                        return True
                return False
            case DeploymentAllocationStatus.IN_PROGRESS:
                return next_ == DeploymentAllocationStatus.CANCELLED
            case DeploymentAllocationStatus.COMPLETED:
                match next_:
                    case DeploymentAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.freshness_hours) + self.ceiling, 2)

    def copy(self) -> DeploymentAllocation:
        return DeploymentAllocation(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            country=self.country,
            attributes=self.attributes,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            floor_value=self.floor_value,
            column=self.column,
            rate=self.rate,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_deployment_allocation(code: str, name: str) -> DeploymentAllocation:
    """Starts a deployment allocation in status planned."""
    return DeploymentAllocation(
        code=code,
        name=name,
        freshness_hours=0,
        country="",
        attributes={},
        ceiling=0.0,
        owner_team="",
        floor_value=0.0,
        column="",
        rate=0.0,
        version=0,
        status=DeploymentAllocationStatus.PLANNED,
    )


class DeploymentAllocationRule(Protocol):
    """A rule a deployment allocation must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentAllocation) -> list[str]: ...


@dataclass
class DeploymentAllocationCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentAllocationFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentAllocation) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class DeploymentAllocationRequiredCodeRule:
    message: str

    def check(self, item: DeploymentAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentAllocationValidator:
    """Runs every rule of a deployment allocation."""

    rules: list[DeploymentAllocationRule]

    def validate(self, item: DeploymentAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_allocation_validator() -> DeploymentAllocationValidator:
    return DeploymentAllocationValidator(
        rules=[DeploymentAllocationCodePrefixRule(prefix="OPS"), DeploymentAllocationFloorValueRangeRule(min=1.4, max=486.7), DeploymentAllocationRequiredCodeRule(message="deployment allocation needs a value")],
    )


class DeploymentAllocationStore(Protocol):
    """Keeps deployment allocations by code."""

    def find(self, code: str) -> DeploymentAllocation | None: ...

    def save(self, item: DeploymentAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentAllocation]: ...


@dataclass
class MemoryDeploymentAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentAllocation]
    order: list[str]

    def find(self, code: str) -> DeploymentAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentAllocation) -> None:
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

    def list(self) -> list[DeploymentAllocation]:
        out: list[DeploymentAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_allocation_store() -> DeploymentAllocationStore:
    return MemoryDeploymentAllocationStore(items={}, order=[])


@dataclass
class CachedDeploymentAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentAllocationStore
    entries: dict[str, DeploymentAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentAllocation]:
        return self.inner.list()


def new_cached_deployment_allocation_store(
    inner: MemoryDeploymentAllocationStore,
    ttl: int,
    clock: Clock,
) -> DeploymentAllocationStore:
    return CachedDeploymentAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentAllocationQuery:
    """Selects deployment allocations. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentAllocation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentAllocation]) -> list[DeploymentAllocation]:
        matched: list[DeploymentAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_allocations(
    store: DeploymentAllocationStore,
    query: DeploymentAllocationQuery,
) -> list[DeploymentAllocation]:
    return query.apply(store.list())


class DeploymentAllocationFactor(Protocol):
    """One step of the deployment allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentAllocation, value: float) -> float: ...


@dataclass
class FlaggedDeploymentAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeploymentAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDeploymentAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryDeploymentAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DeploymentAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDeploymentAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentAllocationEngine:
    """Runs the deployment allocation steps in order and keeps a trace of each."""

    steps: list[DeploymentAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeploymentAllocation) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[DeploymentAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_deployment_allocation_engine(flags: Registry) -> DeploymentAllocationEngine:
    return DeploymentAllocationEngine(
        steps=[FlaggedDeploymentAllocationAdjuster(flags=flags, flag="deployment-allocation-legacy", percent=2.5), RoundingDeploymentAllocationAdjuster(step=0.5), PercentDeploymentAllocationAdjuster(percent=-19.3), CountryDeploymentAllocationAdjuster(factors={"central": 1.11}), CapDeploymentAllocationAdjuster(cap=15858.0)],
        trace=[],
        floor=1.4,
        ceiling=68829.8,
    )


def deployment_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def deployment_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_deployment_allocation_code(code: str) -> str:
    """Puts a deployment allocation code in its canonical DA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DA-"):
        return clean
    return f"DA-{clean.replace(' ', '-')}"
