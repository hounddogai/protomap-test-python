"""Scheduled mapping policies: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.tier.default_sync_run_policy import (
    DefaultSyncRunPolicy,
    normalize_default_sync_run_policy_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledMappingPolicyStatus(StrEnum):
    """Where a scheduled mapping policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledMappingPolicy:
    """A scheduled mapping policy. Its code is unique within a tenant."""

    code: str
    title: str
    tags: list[str]
    owner_team: str
    external_ref: str
    created_at: int
    name: str
    capacity: int
    weight: float
    retries: int
    column: str
    status: ScheduledMappingPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingPolicyStatus) -> bool:
        match self.status:
            case ScheduledMappingPolicyStatus.PLANNED:
                match next_:
                    case ScheduledMappingPolicyStatus.CANCELLED:
                        return True
                return False
            case ScheduledMappingPolicyStatus.SCHEDULED:
                return next_ == ScheduledMappingPolicyStatus.IN_PROGRESS or next_ == ScheduledMappingPolicyStatus.COMPLETED
            case ScheduledMappingPolicyStatus.IN_PROGRESS:
                return next_ == ScheduledMappingPolicyStatus.COMPLETED
            case ScheduledMappingPolicyStatus.COMPLETED:
                match next_:
                    case ScheduledMappingPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMappingPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.created_at) + self.weight, 2)

    def copy(self) -> ScheduledMappingPolicy:
        return ScheduledMappingPolicy(
            code=self.code,
            title=self.title,
            tags=self.tags,
            owner_team=self.owner_team,
            external_ref=self.external_ref,
            created_at=self.created_at,
            name=self.name,
            capacity=self.capacity,
            weight=self.weight,
            retries=self.retries,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_mapping_policy(code: str, title: str) -> ScheduledMappingPolicy:
    """Starts a scheduled mapping policy in status planned."""
    return ScheduledMappingPolicy(
        code=code,
        title=title,
        tags=[],
        owner_team="",
        external_ref="",
        created_at=0,
        name="",
        capacity=0,
        weight=0.0,
        retries=0,
        column="",
        status=ScheduledMappingPolicyStatus.PLANNED,
    )


class ScheduledMappingPolicyRule(Protocol):
    """A rule a scheduled mapping policy must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMappingPolicy) -> list[str]: ...


@dataclass
class ScheduledMappingPolicyCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMappingPolicy) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMappingPolicyRequiredCodeRule:
    message: str

    def check(self, item: ScheduledMappingPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingPolicyRequiredExternalRefRule:
    message: str

    def check(self, item: ScheduledMappingPolicy) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingPolicyRequiredOwnerTeamRule:
    message: str

    def check(self, item: ScheduledMappingPolicy) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingPolicyTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledMappingPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMappingPolicyWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledMappingPolicy) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMappingPolicyValidator:
    """Runs every rule of a scheduled mapping policy."""

    rules: list[ScheduledMappingPolicyRule]

    def validate(self, item: ScheduledMappingPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMappingPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMappingPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_mapping_policy_validator() -> ScheduledMappingPolicyValidator:
    return ScheduledMappingPolicyValidator(
        rules=[ScheduledMappingPolicyCreatedAtRangeRule(min=80, max=1000), ScheduledMappingPolicyRequiredCodeRule(message="scheduled mapping policy needs this field"), ScheduledMappingPolicyRequiredExternalRefRule(message="scheduled mapping policy needs this field"), ScheduledMappingPolicyRequiredOwnerTeamRule(message="scheduled mapping policy needs this field"), ScheduledMappingPolicyTitleLengthRule(max_length=1000), ScheduledMappingPolicyWeightRangeRule(min=8.5, max=3169.2)],
    )


class ScheduledMappingPolicyStore(Protocol):
    """Keeps scheduled mapping policies by code."""

    def find(self, code: str) -> ScheduledMappingPolicy | None: ...

    def save(self, item: ScheduledMappingPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMappingPolicy]: ...


@dataclass
class MemoryScheduledMappingPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMappingPolicy]
    order: list[str]

    def find(self, code: str) -> ScheduledMappingPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMappingPolicy) -> None:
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

    def list(self) -> list[ScheduledMappingPolicy]:
        out: list[ScheduledMappingPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_mapping_policy_store() -> ScheduledMappingPolicyStore:
    return MemoryScheduledMappingPolicyStore(items={}, order=[])


@dataclass
class CachedScheduledMappingPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMappingPolicyStore
    entries: dict[str, ScheduledMappingPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMappingPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMappingPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMappingPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMappingPolicy]:
        return self.inner.list()


def new_cached_scheduled_mapping_policy_store(
    inner: MemoryScheduledMappingPolicyStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMappingPolicyStore:
    return CachedScheduledMappingPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMappingPolicyQuery:
    """Selects scheduled mapping policies. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMappingPolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMappingPolicy]) -> list[ScheduledMappingPolicy]:
        matched: list[ScheduledMappingPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_mapping_policies(
    store: ScheduledMappingPolicyStore,
    query: ScheduledMappingPolicyQuery,
) -> list[ScheduledMappingPolicy]:
    return query.apply(store.list())


class ScheduledMappingPolicyFactor(Protocol):
    """One step of the scheduled mapping policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMappingPolicy, value: float) -> float: ...


@dataclass
class OwnerTeamScheduledMappingPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ScheduledMappingPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledMappingPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMappingPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledMappingPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledMappingPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledMappingPolicyEngine:
    """Runs the scheduled mapping policy steps in order and keeps a trace of each."""

    steps: list[ScheduledMappingPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledMappingPolicy) -> float:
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

    def evaluate_all(self, items: list[ScheduledMappingPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_mapping_policy_engine() -> ScheduledMappingPolicyEngine:
    return ScheduledMappingPolicyEngine(
        steps=[OwnerTeamScheduledMappingPolicyAdjuster(factors={"south": 1.22, "retail": 1.18}), RoundingScheduledMappingPolicyAdjuster(step=0.05), CapScheduledMappingPolicyAdjuster(cap=32828.0)],
        trace=[],
        floor=2.3,
        ceiling=79685.2,
    )


@dataclass
class ScheduledMappingPolicyCoordinator:
    """Moves scheduled mapping policies through their life cycle and keeps a journal of what it did."""

    store: ScheduledMappingPolicyStore
    validator: ScheduledMappingPolicyValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledMappingPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled mapping policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledMappingPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled mapping policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledMappingPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled mapping policy {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_mapping_policy_coordinator(
    store: ScheduledMappingPolicyStore,
    clock: Clock,
) -> ScheduledMappingPolicyCoordinator:
    return ScheduledMappingPolicyCoordinator(
        store=store,
        validator=default_scheduled_mapping_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_mapping_policy_engine(),
    )


def classify_scheduled_mapping_policy(score: float) -> str:
    """Names the band a scheduled mapping policy score falls in."""
    if score < 8.5:
        return "critical"
    if score < 22.1:
        return "medium"
    if score < 49.7:
        return "ok"
    return "high"


def scheduled_mapping_policy_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def scheduled_mapping_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69335.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69335.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_sync_run_policies_for_policy(items: list[DefaultSyncRunPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_scheduled_mapping_policies_from_policy(
    items: list[DefaultSyncRunPolicy],
) -> list[ScheduledMappingPolicy]:
    out: list[ScheduledMappingPolicy] = []
    for item in items:
        derived = new_scheduled_mapping_policy(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def score_scheduled_mapping_policy(item: ScheduledMappingPolicy) -> str:
    return normalize_default_sync_run_policy_code(item.code)
