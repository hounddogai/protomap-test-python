"""Regional idle cluster slots: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.policy.global_chargeback_exception import (
    GlobalChargebackException,
    global_chargeback_exception_weight,
)
from acme_data.domains.costops.idle_cluster.cluster_window.idle_cluster_quota import IdleClusterQuota
from acme_data.domains.costops.idle_cluster.cluster_window.idle_cluster_target import classify_idle_cluster_target
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalIdleClusterSlotStatus(StrEnum):
    """Where a regional idle cluster slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalIdleClusterSlot:
    """A regional idle cluster slot. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    attributes: dict[str, str]
    expires_at: int
    owner_id: str
    created_at: int
    channel: str
    model_id: str
    column: str
    status: RegionalIdleClusterSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIdleClusterSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalIdleClusterSlotStatus) -> bool:
        match self.status:
            case RegionalIdleClusterSlotStatus.PLANNED:
                return next_ == RegionalIdleClusterSlotStatus.IN_PROGRESS or next_ == RegionalIdleClusterSlotStatus.CANCELLED
            case RegionalIdleClusterSlotStatus.SCHEDULED:
                return next_ == RegionalIdleClusterSlotStatus.COMPLETED
            case RegionalIdleClusterSlotStatus.IN_PROGRESS:
                match next_:
                    case RegionalIdleClusterSlotStatus.COMPLETED | RegionalIdleClusterSlotStatus.CANCELLED:
                        return True
                return False
            case RegionalIdleClusterSlotStatus.COMPLETED:
                return next_ == RegionalIdleClusterSlotStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalIdleClusterSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional idle cluster slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional idle cluster slot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(float(self.created_at) - float(self.expires_at), 2)

    def copy(self) -> RegionalIdleClusterSlot:
        return RegionalIdleClusterSlot(
            code=self.code,
            label=self.label,
            score=self.score,
            attributes=self.attributes,
            expires_at=self.expires_at,
            owner_id=self.owner_id,
            created_at=self.created_at,
            channel=self.channel,
            model_id=self.model_id,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_idle_cluster_slot(code: str, label: str) -> RegionalIdleClusterSlot:
    """Starts a regional idle cluster slot in status planned."""
    return RegionalIdleClusterSlot(
        code=code,
        label=label,
        score=0.0,
        attributes={},
        expires_at=0,
        owner_id="",
        created_at=0,
        channel="",
        model_id="",
        column="",
        status=RegionalIdleClusterSlotStatus.PLANNED,
    )


class RegionalIdleClusterSlotRule(Protocol):
    """A rule a regional idle cluster slot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIdleClusterSlot) -> list[str]: ...


@dataclass
class RegionalIdleClusterSlotCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalIdleClusterSlot) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class RegionalIdleClusterSlotChannelLengthRule:
    max_length: int

    def check(self, item: RegionalIdleClusterSlot) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIdleClusterSlotOwnerIdLengthRule:
    max_length: int

    def check(self, item: RegionalIdleClusterSlot) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIdleClusterSlotValidator:
    """Runs every rule of a regional idle cluster slot."""

    rules: list[RegionalIdleClusterSlotRule]

    def validate(self, item: RegionalIdleClusterSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalIdleClusterSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIdleClusterSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_idle_cluster_slot_validator() -> RegionalIdleClusterSlotValidator:
    return RegionalIdleClusterSlotValidator(
        rules=[RegionalIdleClusterSlotCreatedAtRangeRule(min=120, max=86400), RegionalIdleClusterSlotChannelLengthRule(max_length=80), RegionalIdleClusterSlotOwnerIdLengthRule(max_length=120)],
    )


class RegionalIdleClusterSlotStore(Protocol):
    """Keeps regional idle cluster slots by code."""

    def find(self, code: str) -> RegionalIdleClusterSlot | None: ...

    def save(self, item: RegionalIdleClusterSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIdleClusterSlot]: ...


@dataclass
class MemoryRegionalIdleClusterSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIdleClusterSlot]
    order: list[str]

    def find(self, code: str) -> RegionalIdleClusterSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIdleClusterSlot) -> None:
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

    def list(self) -> list[RegionalIdleClusterSlot]:
        out: list[RegionalIdleClusterSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_idle_cluster_slot_store() -> RegionalIdleClusterSlotStore:
    return MemoryRegionalIdleClusterSlotStore(items={}, order=[])


@dataclass
class CachedRegionalIdleClusterSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIdleClusterSlotStore
    entries: dict[str, RegionalIdleClusterSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIdleClusterSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIdleClusterSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIdleClusterSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIdleClusterSlot]:
        return self.inner.list()


def new_cached_regional_idle_cluster_slot_store(
    inner: MemoryRegionalIdleClusterSlotStore,
    ttl: int,
    clock: Clock,
) -> RegionalIdleClusterSlotStore:
    return CachedRegionalIdleClusterSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIdleClusterSlotQuery:
    """Selects regional idle cluster slots. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIdleClusterSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIdleClusterSlot]) -> list[RegionalIdleClusterSlot]:
        matched: list[RegionalIdleClusterSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_idle_cluster_slots(
    store: RegionalIdleClusterSlotStore,
    query: RegionalIdleClusterSlotQuery,
) -> list[RegionalIdleClusterSlot]:
    return query.apply(store.list())


class RegionalIdleClusterSlotModifier(Protocol):
    """One step of the regional idle cluster slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalIdleClusterSlot, value: float) -> float: ...


@dataclass
class ChannelRegionalIdleClusterSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RegionalIdleClusterSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalIdleClusterSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalIdleClusterSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalIdleClusterSlotCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: RegionalIdleClusterSlot, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class CapRegionalIdleClusterSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalIdleClusterSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalIdleClusterSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalIdleClusterSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalIdleClusterSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalIdleClusterSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalIdleClusterSlotEngine:
    """Runs the regional idle cluster slot steps in order and keeps a trace of each."""

    steps: list[RegionalIdleClusterSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalIdleClusterSlot) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[RegionalIdleClusterSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_idle_cluster_slot_engine() -> RegionalIdleClusterSlotEngine:
    return RegionalIdleClusterSlotEngine(
        steps=[ChannelRegionalIdleClusterSlotAdjuster(factors={"east": 1.25, "retail": 1.17, "north": 0.77}), RoundingRegionalIdleClusterSlotAdjuster(step=0.5), RegionalIdleClusterSlotCreatedAtOffsetAdjuster(weight=1.83), CapRegionalIdleClusterSlotAdjuster(cap=36380.0), TieredRegionalIdleClusterSlotAdjuster(bounds=[3312.0, 6973.0, 7335.0, 9293.0], rates=[0.96, 1.03, 1.02, 1.17]), MinimumRegionalIdleClusterSlotAdjuster(minimum=15.7)],
        trace=[],
        floor=3.7,
        ceiling=47626.6,
    )


@dataclass
class RegionalIdleClusterSlotWorkflow:
    """Moves regional idle cluster slots through their life cycle and keeps a journal of what it did."""

    store: RegionalIdleClusterSlotStore
    validator: RegionalIdleClusterSlotValidator
    clock: Clock
    journal: list[str]
    engine: RegionalIdleClusterSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalIdleClusterSlotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalIdleClusterSlotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster slot {code} not found")
        result = self.engine.price(item)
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


def new_regional_idle_cluster_slot_workflow(
    store: RegionalIdleClusterSlotStore,
    clock: Clock,
) -> RegionalIdleClusterSlotWorkflow:
    return RegionalIdleClusterSlotWorkflow(
        store=store,
        validator=default_regional_idle_cluster_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_idle_cluster_slot_engine(),
    )


def regional_idle_cluster_slot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_regional_idle_cluster_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_idle_cluster_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26069.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26069.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_idle_cluster_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-idle-cluster-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_idle_cluster_quotas_for_slot(items: list[IdleClusterQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_regional_idle_cluster_slots_from_quota(items: list[IdleClusterQuota]) -> list[RegionalIdleClusterSlot]:
    out: list[RegionalIdleClusterSlot] = []
    for item in items:
        derived = new_regional_idle_cluster_slot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_regional_idle_cluster_slot(item: RegionalIdleClusterSlot) -> str:
    return classify_idle_cluster_target(item.net_load())


def summarize_global_chargeback_exceptions_for_slot(items: list[GlobalChargebackException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_regional_idle_cluster_slots_from_exception(
    items: list[GlobalChargebackException],
) -> list[RegionalIdleClusterSlot]:
    out: list[RegionalIdleClusterSlot] = []
    for item in items:
        derived = new_regional_idle_cluster_slot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_regional_idle_cluster_slot(item: RegionalIdleClusterSlot) -> float:
    return global_chargeback_exception_weight(6, True)
