"""Deployment groups: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class DeploymentGroupStatus(StrEnum):
    """Where a deployment group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentGroup:
    """A deployment group as the deployment team keeps it."""

    code: str
    title: str
    label: str
    unit: str
    discount: float
    cost: float
    model_id: str
    summary: str
    capacity: int
    status: DeploymentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentGroupStatus) -> bool:
        match self.status:
            case DeploymentGroupStatus.NEW:
                return next_ == DeploymentGroupStatus.QUEUED or next_ == DeploymentGroupStatus.RUNNING
            case DeploymentGroupStatus.QUEUED:
                match next_:
                    case DeploymentGroupStatus.RUNNING | DeploymentGroupStatus.DONE:
                        return True
                return False
            case DeploymentGroupStatus.RUNNING:
                return next_ == DeploymentGroupStatus.DONE
            case DeploymentGroupStatus.DONE:
                match next_:
                    case DeploymentGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'deployment group'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.capacity) - self.discount, 2)

    def copy(self) -> DeploymentGroup:
        return DeploymentGroup(
            code=self.code,
            title=self.title,
            label=self.label,
            unit=self.unit,
            discount=self.discount,
            cost=self.cost,
            model_id=self.model_id,
            summary=self.summary,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_deployment_group(code: str, title: str) -> DeploymentGroup:
    """Starts a deployment group in status new."""
    return DeploymentGroup(
        code=code,
        title=title,
        label="",
        unit="",
        discount=0.0,
        cost=0.0,
        model_id="",
        summary="",
        capacity=0,
        status=DeploymentGroupStatus.NEW,
    )


class DeploymentGroupStore(Protocol):
    """Keeps deployment groups by code."""

    def find(self, code: str) -> DeploymentGroup | None: ...

    def save(self, item: DeploymentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentGroup]: ...


@dataclass
class MemoryDeploymentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentGroup]
    order: list[str]

    def find(self, code: str) -> DeploymentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentGroup) -> None:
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

    def list(self) -> list[DeploymentGroup]:
        out: list[DeploymentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_group_store() -> DeploymentGroupStore:
    return MemoryDeploymentGroupStore(items={}, order=[])


@dataclass
class CachedDeploymentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentGroupStore
    entries: dict[str, DeploymentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentGroup]:
        return self.inner.list()


def new_cached_deployment_group_store(
    inner: MemoryDeploymentGroupStore,
    ttl: int,
    clock: Clock,
) -> DeploymentGroupStore:
    return CachedDeploymentGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentGroupQuery:
    """Selects deployment groups. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentGroup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentGroup]) -> list[DeploymentGroup]:
        matched: list[DeploymentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_groups(store: DeploymentGroupStore, query: DeploymentGroupQuery) -> list[DeploymentGroup]:
    return query.apply(store.list())


class DeploymentGroupModifier(Protocol):
    """One step of the deployment group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentGroup, value: float) -> float: ...


@dataclass
class MinimumDeploymentGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitDeploymentGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: DeploymentGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDeploymentGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDeploymentGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeploymentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentGroupEngine:
    """Runs the deployment group steps in order and keeps a trace of each."""

    steps: list[DeploymentGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeploymentGroup) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_deployment_group_engine(flags: Registry) -> DeploymentGroupEngine:
    return DeploymentGroupEngine(
        steps=[MinimumDeploymentGroupAdjuster(minimum=0.9), UnitDeploymentGroupAdjuster(factors={"north": 0.98, "central": 0.8}), RoundingDeploymentGroupAdjuster(step=1.0), FlaggedDeploymentGroupAdjuster(flags=flags, flag="deployment-group-strict", percent=6.9), CapDeploymentGroupAdjuster(cap=41627.0)],
        trace=[],
        floor=1.3,
        ceiling=65072.9,
    )


def classify_deployment_group(score: float) -> str:
    """Names the band a deployment group score falls in."""
    if score < 41.9:
        return "critical"
    if score < 57.6:
        return "high"
    if score < 96.6:
        return "low"
    return "minimal"


def normalize_deployment_group_code(code: str) -> str:
    """Puts a deployment group code in its canonical DG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DG-"):
        return clean
    return f"DG-{clean.replace(' ', '-')}"


def deployment_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def deployment_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
