"""Scheduled deployment policies: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledDeploymentPolicyStatus(StrEnum):
    """Where a scheduled deployment policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledDeploymentPolicy:
    """One scheduled deployment policy, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    partition: str
    retries: int
    row_count: int
    tags: list[str]
    status: ScheduledDeploymentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeploymentPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeploymentPolicyStatus) -> bool:
        match self.status:
            case ScheduledDeploymentPolicyStatus.IDLE:
                return next_ == ScheduledDeploymentPolicyStatus.WARMING or next_ == ScheduledDeploymentPolicyStatus.STOPPED
            case ScheduledDeploymentPolicyStatus.WARMING:
                match next_:
                    case ScheduledDeploymentPolicyStatus.DRAINING | ScheduledDeploymentPolicyStatus.STOPPED:
                        return True
                return False
            case ScheduledDeploymentPolicyStatus.READY:
                match next_:
                    case ScheduledDeploymentPolicyStatus.STOPPED:
                        return True
                return False
            case ScheduledDeploymentPolicyStatus.DRAINING:
                match next_:
                    case ScheduledDeploymentPolicyStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDeploymentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled deployment policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.retries) - self.ceiling, 2)

    def copy(self) -> ScheduledDeploymentPolicy:
        return ScheduledDeploymentPolicy(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            partition=self.partition,
            retries=self.retries,
            row_count=self.row_count,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_deployment_policy(code: str, name: str) -> ScheduledDeploymentPolicy:
    """Starts a scheduled deployment policy in status idle."""
    return ScheduledDeploymentPolicy(
        code=code,
        name=name,
        ceiling=0.0,
        partition="",
        retries=0,
        row_count=0,
        tags=[],
        status=ScheduledDeploymentPolicyStatus.IDLE,
    )


class ScheduledDeploymentPolicyStore(Protocol):
    """Keeps scheduled deployment policies by code."""

    def find(self, code: str) -> ScheduledDeploymentPolicy | None: ...

    def save(self, item: ScheduledDeploymentPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDeploymentPolicy]: ...


@dataclass
class MemoryScheduledDeploymentPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDeploymentPolicy]
    order: list[str]

    def find(self, code: str) -> ScheduledDeploymentPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDeploymentPolicy) -> None:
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

    def list(self) -> list[ScheduledDeploymentPolicy]:
        out: list[ScheduledDeploymentPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_deployment_policy_store() -> ScheduledDeploymentPolicyStore:
    return MemoryScheduledDeploymentPolicyStore(items={}, order=[])


@dataclass
class CachedScheduledDeploymentPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDeploymentPolicyStore
    entries: dict[str, ScheduledDeploymentPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDeploymentPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDeploymentPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDeploymentPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDeploymentPolicy]:
        return self.inner.list()


def new_cached_scheduled_deployment_policy_store(
    inner: MemoryScheduledDeploymentPolicyStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDeploymentPolicyStore:
    return CachedScheduledDeploymentPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDeploymentPolicyQuery:
    """Selects scheduled deployment policies. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDeploymentPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDeploymentPolicy]) -> list[ScheduledDeploymentPolicy]:
        matched: list[ScheduledDeploymentPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_deployment_policies(
    store: ScheduledDeploymentPolicyStore,
    query: ScheduledDeploymentPolicyQuery,
) -> list[ScheduledDeploymentPolicy]:
    return query.apply(store.list())


class ScheduledDeploymentPolicyAdjuster(Protocol):
    """One step of the scheduled deployment policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeploymentPolicy, value: float) -> float: ...


@dataclass
class FlaggedScheduledDeploymentPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDeploymentPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledDeploymentPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledDeploymentPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameScheduledDeploymentPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledDeploymentPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledDeploymentPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDeploymentPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledDeploymentPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDeploymentPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledDeploymentPolicyRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: ScheduledDeploymentPolicy, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class ScheduledDeploymentPolicyEngine:
    """Runs the scheduled deployment policy steps in order and keeps a trace of each."""

    steps: list[ScheduledDeploymentPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledDeploymentPolicy) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledDeploymentPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_deployment_policy_engine(flags: Registry) -> ScheduledDeploymentPolicyEngine:
    return ScheduledDeploymentPolicyEngine(
        steps=[FlaggedScheduledDeploymentPolicyAdjuster(flags=flags, flag="scheduled-deployment-policy-scheduled", percent=-9.0), MinimumScheduledDeploymentPolicyAdjuster(minimum=42.2), NameScheduledDeploymentPolicyAdjuster(factors={"retail": 1.26, "east": 0.75, "central": 1.15}), CapScheduledDeploymentPolicyAdjuster(cap=37334.0), RoundingScheduledDeploymentPolicyAdjuster(step=0.05), ScheduledDeploymentPolicyRowCountOffsetAdjuster(weight=0.63)],
        trace=[],
        floor=0.1,
        ceiling=96248.0,
    )


@dataclass
class ScheduledDeploymentPolicyView:
    """How screens and exports show a scheduled deployment policy."""

    code_text: str
    name_text: str
    ceiling: str
    partition: str
    retries: str
    row_count_text: str
    status_label: str


def to_scheduled_deployment_policy_view(item: ScheduledDeploymentPolicy) -> ScheduledDeploymentPolicyView:
    return ScheduledDeploymentPolicyView(
        code_text=item.code,
        name_text=item.name,
        ceiling=format(item.ceiling, ".2f"),
        partition=item.partition,
        retries=str(item.retries),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_deployment_policy_views(
    items: list[ScheduledDeploymentPolicy],
) -> list[ScheduledDeploymentPolicyView]:
    views: list[ScheduledDeploymentPolicyView] = []
    for item in items:
        views.append(to_scheduled_deployment_policy_view(item))
    return views


def sum_scheduled_deployment_policy_view(view: ScheduledDeploymentPolicyView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_retries = int(view.retries)
    parsed_row_count = int(view.row_count_text)
    return parsed_ceiling + float(parsed_retries) + float(parsed_row_count)


def probe_scheduled_deployment_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-deployment-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_deployment_policy_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_scheduled_deployment_policy(score: float) -> str:
    """Names the band a scheduled deployment policy score falls in."""
    if score < 16.6:
        return "ok"
    if score < 17.4:
        return "low"
    if score < 86.6:
        return "elevated"
    return "critical"


def scheduled_deployment_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
