"""Rollback milestones: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.quota.rollback_baseline import normalize_rollback_baseline_code
from acme_data.domains.mlops.rollback.quota.rollback_quota import RollbackQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RollbackMilestoneStatus(StrEnum):
    """Where a rollback milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackMilestone:
    """A rollback milestone as the rollback team keeps it."""

    code: str
    title: str
    maximum: float
    name: str
    checksum: str
    updated_at: int
    status: RollbackMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackMilestoneStatus) -> bool:
        match self.status:
            case RollbackMilestoneStatus.PROPOSED:
                match next_:
                    case RollbackMilestoneStatus.REJECTED:
                        return True
                return False
            case RollbackMilestoneStatus.APPROVED:
                match next_:
                    case RollbackMilestoneStatus.REJECTED:
                        return True
                return False
            case RollbackMilestoneStatus.REJECTED:
                match next_:
                    case RollbackMilestoneStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'rollback milestone'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.maximum + float(self.updated_at), 2)

    def copy(self) -> RollbackMilestone:
        return RollbackMilestone(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            name=self.name,
            checksum=self.checksum,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rollback_milestone(code: str, title: str) -> RollbackMilestone:
    """Starts a rollback milestone in status proposed."""
    return RollbackMilestone(
        code=code,
        title=title,
        maximum=0.0,
        name="",
        checksum="",
        updated_at=0,
        status=RollbackMilestoneStatus.PROPOSED,
    )


class RollbackMilestoneRule(Protocol):
    """A rule a rollback milestone must pass. Check returns its problems, or none."""

    def check(self, item: RollbackMilestone) -> list[str]: ...


@dataclass
class RollbackMilestoneNameLengthRule:
    max_length: int

    def check(self, item: RollbackMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: RollbackMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackMilestoneAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollbackMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class RollbackMilestoneUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollbackMilestone) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RollbackMilestoneMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollbackMilestone) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RollbackMilestoneRequiredChecksumRule:
    message: str

    def check(self, item: RollbackMilestone) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackMilestoneValidator:
    """Runs every rule of a rollback milestone."""

    rules: list[RollbackMilestoneRule]

    def validate(self, item: RollbackMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_milestone_validator() -> RollbackMilestoneValidator:
    return RollbackMilestoneValidator(
        rules=[RollbackMilestoneNameLengthRule(max_length=32), RollbackMilestoneTitleLengthRule(max_length=80), RollbackMilestoneAllowedTitleRule(allowed=[]), RollbackMilestoneUpdatedAtRangeRule(min=255, max=3600), RollbackMilestoneMaximumRangeRule(min=9.8, max=2145.7), RollbackMilestoneRequiredChecksumRule(message="rollback milestone needs an entry")],
    )


class RollbackMilestoneStore(Protocol):
    """Keeps rollback milestones by code."""

    def find(self, code: str) -> RollbackMilestone | None: ...

    def save(self, item: RollbackMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackMilestone]: ...


@dataclass
class MemoryRollbackMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackMilestone]
    order: list[str]

    def find(self, code: str) -> RollbackMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackMilestone) -> None:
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

    def list(self) -> list[RollbackMilestone]:
        out: list[RollbackMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_milestone_store() -> RollbackMilestoneStore:
    return MemoryRollbackMilestoneStore(items={}, order=[])


@dataclass
class CachedRollbackMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackMilestoneStore
    entries: dict[str, RollbackMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackMilestone]:
        return self.inner.list()


def new_cached_rollback_milestone_store(
    inner: MemoryRollbackMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RollbackMilestoneStore:
    return CachedRollbackMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackMilestoneQuery:
    """Selects rollback milestones. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackMilestone]) -> list[RollbackMilestone]:
        matched: list[RollbackMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_milestones(
    store: RollbackMilestoneStore,
    query: RollbackMilestoneQuery,
) -> list[RollbackMilestone]:
    return query.apply(store.list())


class RollbackMilestoneStep(Protocol):
    """One step of the rollback milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackMilestone, value: float) -> float: ...


@dataclass
class TieredRollbackMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleRollbackMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollbackMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollbackMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollbackMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollbackMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollbackMilestoneEngine:
    """Runs the rollback milestone steps in order and keeps a trace of each."""

    steps: list[RollbackMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackMilestone) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[RollbackMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_milestone_engine(flags: Registry) -> RollbackMilestoneEngine:
    return RollbackMilestoneEngine(
        steps=[TieredRollbackMilestoneAdjuster(bounds=[1066.0, 6179.0], rates=[0.94, 1.16]), TitleRollbackMilestoneAdjuster(factors={"north": 0.71, "east": 1.38, "west": 1.08}), CapRollbackMilestoneAdjuster(cap=5664.0), FlaggedRollbackMilestoneAdjuster(flags=flags, flag="rollback-milestone-scheduled", percent=0.9), MinimumRollbackMilestoneAdjuster(minimum=3.7)],
        trace=[],
        floor=0.2,
        ceiling=38163.1,
    )


@dataclass
class RollbackMilestoneManager:
    """Moves rollback milestones through their life cycle and keeps a journal of what it did."""

    store: RollbackMilestoneStore
    validator: RollbackMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: RollbackMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rollback_milestone_manager(
    store: RollbackMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> RollbackMilestoneManager:
    return RollbackMilestoneManager(
        store=store,
        validator=default_rollback_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_milestone_engine(flags),
    )


def classify_rollback_milestone(score: float) -> str:
    """Names the band a rollback milestone score falls in."""
    if score < 15.9:
        return "low"
    if score < 18.7:
        return "high"
    return "critical"


def rollback_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rollback_quotas_for_milestone(items: list[RollbackQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_rollback_milestones_from_quota(items: list[RollbackQuota]) -> list[RollbackMilestone]:
    out: list[RollbackMilestone] = []
    for item in items:
        derived = new_rollback_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_rollback_milestone(item: RollbackMilestone) -> str:
    return normalize_rollback_baseline_code(item.code)
