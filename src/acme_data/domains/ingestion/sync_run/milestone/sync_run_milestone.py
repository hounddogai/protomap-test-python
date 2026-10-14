"""Sync run milestones: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.variance.backfill_forecast import BackfillForecast
from acme_data.domains.ingestion.backfill.variance.backfill_variance import normalize_backfill_variance_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SyncRunMilestoneStatus(StrEnum):
    """Where a sync run milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SyncRunMilestone:
    """A sync run milestone. Its code is unique within a tenant."""

    code: str
    label: str
    expires_at: int
    batch_size: int
    segment: str
    archived: bool
    revision: int
    channel: str
    status: SyncRunMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SyncRunMilestoneStatus) -> bool:
        match self.status:
            case SyncRunMilestoneStatus.PLANNED:
                return next_ == SyncRunMilestoneStatus.IN_PROGRESS
            case SyncRunMilestoneStatus.SCHEDULED:
                match next_:
                    case SyncRunMilestoneStatus.COMPLETED:
                        return True
                return False
            case SyncRunMilestoneStatus.IN_PROGRESS:
                return next_ == SyncRunMilestoneStatus.COMPLETED
            case SyncRunMilestoneStatus.COMPLETED:
                match next_:
                    case SyncRunMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(float(self.revision) - float(self.expires_at), 2)

    def copy(self) -> SyncRunMilestone:
        return SyncRunMilestone(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            batch_size=self.batch_size,
            segment=self.segment,
            archived=self.archived,
            revision=self.revision,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_sync_run_milestone(code: str, label: str) -> SyncRunMilestone:
    """Starts a sync run milestone in status planned."""
    return SyncRunMilestone(
        code=code,
        label=label,
        expires_at=0,
        batch_size=0,
        segment="",
        archived=False,
        revision=0,
        channel="",
        status=SyncRunMilestoneStatus.PLANNED,
    )


class SyncRunMilestoneRule(Protocol):
    """A rule a sync run milestone must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunMilestone) -> list[str]: ...


@dataclass
class SyncRunMilestoneBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunMilestone) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class SyncRunMilestoneRequiredSegmentRule:
    message: str

    def check(self, item: SyncRunMilestone) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunMilestoneSegmentLengthRule:
    max_length: int

    def check(self, item: SyncRunMilestone) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunMilestoneRequiredCodeRule:
    message: str

    def check(self, item: SyncRunMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunMilestoneRevisionRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunMilestone) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class SyncRunMilestoneValidator:
    """Runs every rule of a sync run milestone."""

    rules: list[SyncRunMilestoneRule]

    def validate(self, item: SyncRunMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_milestone_validator() -> SyncRunMilestoneValidator:
    return SyncRunMilestoneValidator(
        rules=[SyncRunMilestoneBatchSizeRangeRule(min=255, max=86400), SyncRunMilestoneRequiredSegmentRule(message="sync run milestone needs an entry"), SyncRunMilestoneCodePrefixRule(prefix="REF"), SyncRunMilestoneSegmentLengthRule(max_length=16), SyncRunMilestoneRequiredCodeRule(message="sync run milestone needs this field"), SyncRunMilestoneRevisionRangeRule(min=120, max=120)],
    )


class SyncRunMilestoneStore(Protocol):
    """Keeps sync run milestones by code."""

    def find(self, code: str) -> SyncRunMilestone | None: ...

    def save(self, item: SyncRunMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunMilestone]: ...


@dataclass
class MemorySyncRunMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunMilestone]
    order: list[str]

    def find(self, code: str) -> SyncRunMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunMilestone) -> None:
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

    def list(self) -> list[SyncRunMilestone]:
        out: list[SyncRunMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_milestone_store() -> SyncRunMilestoneStore:
    return MemorySyncRunMilestoneStore(items={}, order=[])


@dataclass
class CachedSyncRunMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunMilestoneStore
    entries: dict[str, SyncRunMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunMilestone]:
        return self.inner.list()


def new_cached_sync_run_milestone_store(
    inner: MemorySyncRunMilestoneStore,
    ttl: int,
    clock: Clock,
) -> SyncRunMilestoneStore:
    return CachedSyncRunMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunMilestoneQuery:
    """Selects sync run milestones. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunMilestone) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunMilestone]) -> list[SyncRunMilestone]:
        matched: list[SyncRunMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_milestones(store: SyncRunMilestoneStore, query: SyncRunMilestoneQuery) -> list[SyncRunMilestone]:
    return query.apply(store.list())


class SyncRunMilestoneAdjuster(Protocol):
    """One step of the sync run milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunMilestone, value: float) -> float: ...


@dataclass
class SegmentSyncRunMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SyncRunMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SyncRunMilestoneRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: SyncRunMilestone, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class MinimumSyncRunMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SyncRunMilestoneEngine:
    """Runs the sync run milestone steps in order and keeps a trace of each."""

    steps: list[SyncRunMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunMilestone) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_milestone_engine() -> SyncRunMilestoneEngine:
    return SyncRunMilestoneEngine(
        steps=[SegmentSyncRunMilestoneAdjuster(factors={"north": 0.72, "east": 0.73}), SyncRunMilestoneRevisionOffsetAdjuster(weight=0.2), MinimumSyncRunMilestoneAdjuster(minimum=15.6)],
        trace=[],
        floor=4.5,
        ceiling=27020.5,
    )


@dataclass
class SyncRunMilestoneCoordinator:
    """Moves sync run milestones through their life cycle and keeps a journal of what it did."""

    store: SyncRunMilestoneStore
    validator: SyncRunMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run milestone {code} not found")
        result = self.engine.compute(item)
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


def new_sync_run_milestone_coordinator(store: SyncRunMilestoneStore, clock: Clock) -> SyncRunMilestoneCoordinator:
    return SyncRunMilestoneCoordinator(
        store=store,
        validator=default_sync_run_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_milestone_engine(),
    )


def probe_sync_run_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_sync_run_milestone(score: float) -> str:
    """Names the band a sync run milestone score falls in."""
    if score < 13.1:
        return "medium"
    if score < 95.2:
        return "high"
    return "critical"


def normalize_sync_run_milestone_code(code: str) -> str:
    """Puts a sync run milestone code in its canonical SRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRM-"):
        return clean
    return f"SRM-{clean.replace(' ', '-')}"


def sync_run_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_backfill_forecasts_for_milestone(items: list[BackfillForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_sync_run_milestones_from_forecast(items: list[BackfillForecast]) -> list[SyncRunMilestone]:
    out: list[SyncRunMilestone] = []
    for item in items:
        derived = new_sync_run_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def settle_sync_run_milestone(item: SyncRunMilestone) -> str:
    return normalize_backfill_variance_code(item.code)
