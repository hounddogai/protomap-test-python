"""Rolling partition plan drafts: the record, its stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.slot.replay_cycle import replay_cycle_bucket
from acme_data.domains.streaming.replay.slot.replay_ledger import ReplayLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingPartitionPlanDraftStatus(StrEnum):
    """Where a rolling partition plan draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingPartitionPlanDraft:
    """A rolling partition plan draft as the partition plan team keeps it."""

    code: str
    label: str
    archived: bool
    locale: str
    attributes: dict[str, str]
    freshness_hours: int
    contact_email: str
    timezone: str
    notes: str
    status: RollingPartitionPlanDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingPartitionPlanDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingPartitionPlanDraftStatus) -> bool:
        match self.status:
            case RollingPartitionPlanDraftStatus.CREATED:
                match next_:
                    case RollingPartitionPlanDraftStatus.PUBLISHED | RollingPartitionPlanDraftStatus.RETIRED:
                        return True
                return False
            case RollingPartitionPlanDraftStatus.VALIDATED:
                return next_ == RollingPartitionPlanDraftStatus.RETIRED
            case RollingPartitionPlanDraftStatus.PUBLISHED:
                match next_:
                    case RollingPartitionPlanDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingPartitionPlanDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling partition plan draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling partition plan draft'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> RollingPartitionPlanDraft:
        return RollingPartitionPlanDraft(
            code=self.code,
            label=self.label,
            archived=self.archived,
            locale=self.locale,
            attributes=self.attributes,
            freshness_hours=self.freshness_hours,
            contact_email=self.contact_email,
            timezone=self.timezone,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_partition_plan_draft(code: str, label: str) -> RollingPartitionPlanDraft:
    """Starts a rolling partition plan draft in status created."""
    return RollingPartitionPlanDraft(
        code=code,
        label=label,
        archived=False,
        locale="",
        attributes={},
        freshness_hours=0,
        contact_email="",
        timezone="",
        notes="",
        status=RollingPartitionPlanDraftStatus.CREATED,
    )


class RollingPartitionPlanDraftStore(Protocol):
    """Keeps rolling partition plan drafts by code."""

    def find(self, code: str) -> RollingPartitionPlanDraft | None: ...

    def save(self, item: RollingPartitionPlanDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingPartitionPlanDraft]: ...


@dataclass
class MemoryRollingPartitionPlanDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingPartitionPlanDraft]
    order: list[str]

    def find(self, code: str) -> RollingPartitionPlanDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingPartitionPlanDraft) -> None:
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

    def list(self) -> list[RollingPartitionPlanDraft]:
        out: list[RollingPartitionPlanDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_partition_plan_draft_store() -> RollingPartitionPlanDraftStore:
    return MemoryRollingPartitionPlanDraftStore(items={}, order=[])


@dataclass
class CachedRollingPartitionPlanDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingPartitionPlanDraftStore
    entries: dict[str, RollingPartitionPlanDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingPartitionPlanDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingPartitionPlanDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingPartitionPlanDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingPartitionPlanDraft]:
        return self.inner.list()


def new_cached_rolling_partition_plan_draft_store(
    inner: MemoryRollingPartitionPlanDraftStore,
    ttl: int,
    clock: Clock,
) -> RollingPartitionPlanDraftStore:
    return CachedRollingPartitionPlanDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingPartitionPlanDraftQuery:
    """Selects rolling partition plan drafts. Empty fields match all."""

    locale: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingPartitionPlanDraft) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingPartitionPlanDraft]) -> list[RollingPartitionPlanDraft]:
        matched: list[RollingPartitionPlanDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_partition_plan_drafts(
    store: RollingPartitionPlanDraftStore,
    query: RollingPartitionPlanDraftQuery,
) -> list[RollingPartitionPlanDraft]:
    return query.apply(store.list())


class RollingPartitionPlanDraftFactor(Protocol):
    """One step of the rolling partition plan draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingPartitionPlanDraft, value: float) -> float: ...


@dataclass
class CapRollingPartitionPlanDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingPartitionPlanDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRollingPartitionPlanDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingPartitionPlanDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingPartitionPlanDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingPartitionPlanDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingPartitionPlanDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingPartitionPlanDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingPartitionPlanDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingPartitionPlanDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingPartitionPlanDraftFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RollingPartitionPlanDraft, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class RollingPartitionPlanDraftEngine:
    """Runs the rolling partition plan draft steps in order and keeps a trace of each."""

    steps: list[RollingPartitionPlanDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingPartitionPlanDraft) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RollingPartitionPlanDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_partition_plan_draft_engine(flags: Registry) -> RollingPartitionPlanDraftEngine:
    return RollingPartitionPlanDraftEngine(
        steps=[CapRollingPartitionPlanDraftAdjuster(cap=22334.0), MinimumRollingPartitionPlanDraftAdjuster(minimum=6.9), PercentRollingPartitionPlanDraftAdjuster(percent=6.5), FlaggedRollingPartitionPlanDraftAdjuster(flags=flags, flag="rolling-partition-plan-draft-strict", percent=-3.8), RoundingRollingPartitionPlanDraftAdjuster(step=5.0), RollingPartitionPlanDraftFreshnessHoursOffsetAdjuster(weight=1.94)],
        trace=[],
        floor=1.7,
        ceiling=84918.4,
    )


def rolling_partition_plan_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_partition_plan_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-partition-plan-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_replay_ledgers_for_draft(items: list[ReplayLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_rolling_partition_plan_drafts_from_ledger(items: list[ReplayLedger]) -> list[RollingPartitionPlanDraft]:
    out: list[RollingPartitionPlanDraft] = []
    for item in items:
        derived = new_rolling_partition_plan_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_rolling_partition_plan_draft(item: RollingPartitionPlanDraft) -> str:
    return replay_cycle_bucket(item.measured_value())
