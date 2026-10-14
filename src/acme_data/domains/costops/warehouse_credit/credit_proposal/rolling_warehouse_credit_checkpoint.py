"""Rolling warehouse credit checkpoints: the record, its validation rules, stores, calculation, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.claim.idle_cluster_snapshot import idle_cluster_snapshot_weight
from acme_data.domains.costops.idle_cluster.claim.rolling_idle_cluster_score import RollingIdleClusterScore
from acme_data.domains.costops.warehouse_credit.proposal.global_warehouse_credit_manifest import (
    GlobalWarehouseCreditManifest,
    classify_global_warehouse_credit_manifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingWarehouseCreditCheckpointStatus(StrEnum):
    """Where a rolling warehouse credit checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingWarehouseCreditCheckpoint:
    """The record of a rolling warehouse credit checkpoint and its current status."""

    code: str
    name: str
    pinned: bool
    discount: float
    null_ratio: float
    dataset_id: str
    status: RollingWarehouseCreditCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingWarehouseCreditCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingWarehouseCreditCheckpointStatus) -> bool:
        match self.status:
            case RollingWarehouseCreditCheckpointStatus.DRAFT:
                return next_ == RollingWarehouseCreditCheckpointStatus.PENDING
            case RollingWarehouseCreditCheckpointStatus.PENDING:
                return next_ == RollingWarehouseCreditCheckpointStatus.CLOSED
            case RollingWarehouseCreditCheckpointStatus.ACTIVE:
                match next_:
                    case RollingWarehouseCreditCheckpointStatus.SUSPENDED | RollingWarehouseCreditCheckpointStatus.CLOSED:
                        return True
                return False
            case RollingWarehouseCreditCheckpointStatus.SUSPENDED:
                match next_:
                    case RollingWarehouseCreditCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingWarehouseCreditCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling warehouse credit checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling warehouse credit checkpoint'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.null_ratio + self.discount, 2)

    def copy(self) -> RollingWarehouseCreditCheckpoint:
        return RollingWarehouseCreditCheckpoint(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            discount=self.discount,
            null_ratio=self.null_ratio,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_warehouse_credit_checkpoint(code: str, name: str) -> RollingWarehouseCreditCheckpoint:
    """Starts a rolling warehouse credit checkpoint in status draft."""
    return RollingWarehouseCreditCheckpoint(
        code=code,
        name=name,
        pinned=False,
        discount=0.0,
        null_ratio=0.0,
        dataset_id="",
        status=RollingWarehouseCreditCheckpointStatus.DRAFT,
    )


class RollingWarehouseCreditCheckpointRule(Protocol):
    """A rule a rolling warehouse credit checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RollingWarehouseCreditCheckpoint) -> list[str]: ...


@dataclass
class RollingWarehouseCreditCheckpointRequiredDatasetIdRule:
    message: str

    def check(self, item: RollingWarehouseCreditCheckpoint) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingWarehouseCreditCheckpointPinnedGuardRule:
    limit: float

    def check(self, item: RollingWarehouseCreditCheckpoint) -> list[str]:
        if item.pinned and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RollingWarehouseCreditCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingWarehouseCreditCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class RollingWarehouseCreditCheckpointRequiredNameRule:
    message: str

    def check(self, item: RollingWarehouseCreditCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingWarehouseCreditCheckpointDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RollingWarehouseCreditCheckpoint) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class RollingWarehouseCreditCheckpointNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingWarehouseCreditCheckpoint) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingWarehouseCreditCheckpointValidator:
    """Runs every rule of a rolling warehouse credit checkpoint."""

    rules: list[RollingWarehouseCreditCheckpointRule]

    def validate(self, item: RollingWarehouseCreditCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingWarehouseCreditCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingWarehouseCreditCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_warehouse_credit_checkpoint_validator() -> RollingWarehouseCreditCheckpointValidator:
    return RollingWarehouseCreditCheckpointValidator(
        rules=[RollingWarehouseCreditCheckpointRequiredDatasetIdRule(message="rolling warehouse credit checkpoint needs an entry"), RollingWarehouseCreditCheckpointPinnedGuardRule(limit=4.9), RollingWarehouseCreditCheckpointAllowedNameRule(allowed=["legacy", "fallback", "manual"]), RollingWarehouseCreditCheckpointRequiredNameRule(message="rolling warehouse credit checkpoint needs a value"), RollingWarehouseCreditCheckpointDiscountRangeRule(min=2.1, max=1392.4), RollingWarehouseCreditCheckpointNullRatioRangeRule(min=3.3, max=3875.8)],
    )


class RollingWarehouseCreditCheckpointStore(Protocol):
    """Keeps rolling warehouse credit checkpoints by code."""

    def find(self, code: str) -> RollingWarehouseCreditCheckpoint | None: ...

    def save(self, item: RollingWarehouseCreditCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingWarehouseCreditCheckpoint]: ...


@dataclass
class MemoryRollingWarehouseCreditCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingWarehouseCreditCheckpoint]
    order: list[str]

    def find(self, code: str) -> RollingWarehouseCreditCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingWarehouseCreditCheckpoint) -> None:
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

    def list(self) -> list[RollingWarehouseCreditCheckpoint]:
        out: list[RollingWarehouseCreditCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_warehouse_credit_checkpoint_store() -> RollingWarehouseCreditCheckpointStore:
    return MemoryRollingWarehouseCreditCheckpointStore(items={}, order=[])


@dataclass
class CachedRollingWarehouseCreditCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingWarehouseCreditCheckpointStore
    entries: dict[str, RollingWarehouseCreditCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingWarehouseCreditCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingWarehouseCreditCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingWarehouseCreditCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingWarehouseCreditCheckpoint]:
        return self.inner.list()


def new_cached_rolling_warehouse_credit_checkpoint_store(
    inner: MemoryRollingWarehouseCreditCheckpointStore,
    ttl: int,
    clock: Clock,
) -> RollingWarehouseCreditCheckpointStore:
    return CachedRollingWarehouseCreditCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingWarehouseCreditCheckpointQuery:
    """Selects rolling warehouse credit checkpoints. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingWarehouseCreditCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingWarehouseCreditCheckpoint]) -> list[RollingWarehouseCreditCheckpoint]:
        matched: list[RollingWarehouseCreditCheckpoint] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_warehouse_credit_checkpoints(
    store: RollingWarehouseCreditCheckpointStore,
    query: RollingWarehouseCreditCheckpointQuery,
) -> list[RollingWarehouseCreditCheckpoint]:
    return query.apply(store.list())


class RollingWarehouseCreditCheckpointFactor(Protocol):
    """One step of the rolling warehouse credit checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingWarehouseCreditCheckpoint, value: float) -> float: ...


@dataclass
class RollingWarehouseCreditCheckpointDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: RollingWarehouseCreditCheckpoint, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class NameRollingWarehouseCreditCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingWarehouseCreditCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollingWarehouseCreditCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingWarehouseCreditCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingWarehouseCreditCheckpointEngine:
    """Runs the rolling warehouse credit checkpoint steps in order and keeps a trace of each."""

    steps: list[RollingWarehouseCreditCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingWarehouseCreditCheckpoint) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingWarehouseCreditCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_warehouse_credit_checkpoint_engine(flags: Registry) -> RollingWarehouseCreditCheckpointEngine:
    return RollingWarehouseCreditCheckpointEngine(
        steps=[RollingWarehouseCreditCheckpointDiscountOffsetAdjuster(weight=0.87), NameRollingWarehouseCreditCheckpointAdjuster(factors={"online": 1.25, "central": 1.22, "north": 1.27}), FlaggedRollingWarehouseCreditCheckpointAdjuster(flags=flags, flag="rolling-warehouse-credit-checkpoint-fallback", percent=-3.1)],
        trace=[],
        floor=2.8,
        ceiling=48018.4,
    )


def merge_rolling_warehouse_credit_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_warehouse_credit_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54172.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54172.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_warehouse_credit_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-warehouse-credit-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_idle_cluster_scores_for_checkpoint(items: list[RollingIdleClusterScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_rolling_warehouse_credit_checkpoints_from_score(
    items: list[RollingIdleClusterScore],
) -> list[RollingWarehouseCreditCheckpoint]:
    out: list[RollingWarehouseCreditCheckpoint] = []
    for item in items:
        derived = new_rolling_warehouse_credit_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_rolling_warehouse_credit_checkpoint(item: RollingWarehouseCreditCheckpoint) -> float:
    return idle_cluster_snapshot_weight(2, True)


def summarize_global_warehouse_credit_manifests_for_checkpoint(
    items: list[GlobalWarehouseCreditManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rolling_warehouse_credit_checkpoints_from_manifest(
    items: list[GlobalWarehouseCreditManifest],
) -> list[RollingWarehouseCreditCheckpoint]:
    out: list[RollingWarehouseCreditCheckpoint] = []
    for item in items:
        derived = new_rolling_warehouse_credit_checkpoint(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_rolling_warehouse_credit_checkpoint(item: RollingWarehouseCreditCheckpoint) -> str:
    return classify_global_warehouse_credit_manifest(item.weighted_load())
