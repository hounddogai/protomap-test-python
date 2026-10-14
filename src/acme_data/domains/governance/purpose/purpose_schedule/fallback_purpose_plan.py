"""Fallback purpose plans: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.checkpoint.capped_retention_batch import (
    normalize_capped_retention_batch_code,
)
from acme_data.domains.governance.retention.checkpoint.retention_checkpoint import RetentionCheckpoint
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackPurposePlanStatus(StrEnum):
    """Where a fallback purpose plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackPurposePlan:
    """The record of a fallback purpose plan and its current status."""

    code: str
    title: str
    score: float
    visible: bool
    owner_team: str
    duration_minutes: int
    bytes_scanned: int
    quantity: int
    status: FallbackPurposePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackPurposePlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackPurposePlanStatus) -> bool:
        match self.status:
            case FallbackPurposePlanStatus.PLANNED:
                return next_ == FallbackPurposePlanStatus.IN_PROGRESS or next_ == FallbackPurposePlanStatus.CANCELLED
            case FallbackPurposePlanStatus.SCHEDULED:
                return next_ == FallbackPurposePlanStatus.IN_PROGRESS or next_ == FallbackPurposePlanStatus.CANCELLED
            case FallbackPurposePlanStatus.IN_PROGRESS:
                return next_ == FallbackPurposePlanStatus.CANCELLED
            case FallbackPurposePlanStatus.COMPLETED:
                match next_:
                    case FallbackPurposePlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackPurposePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback purpose plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback purpose plan'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.quantity) + float(self.bytes_scanned), 2)

    def copy(self) -> FallbackPurposePlan:
        return FallbackPurposePlan(
            code=self.code,
            title=self.title,
            score=self.score,
            visible=self.visible,
            owner_team=self.owner_team,
            duration_minutes=self.duration_minutes,
            bytes_scanned=self.bytes_scanned,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_purpose_plan(code: str, title: str) -> FallbackPurposePlan:
    """Starts a fallback purpose plan in status planned."""
    return FallbackPurposePlan(
        code=code,
        title=title,
        score=0.0,
        visible=False,
        owner_team="",
        duration_minutes=0,
        bytes_scanned=0,
        quantity=0,
        status=FallbackPurposePlanStatus.PLANNED,
    )


class FallbackPurposePlanRule(Protocol):
    """A rule a fallback purpose plan must pass. Check returns its problems, or none."""

    def check(self, item: FallbackPurposePlan) -> list[str]: ...


@dataclass
class FallbackPurposePlanOwnerTeamLengthRule:
    max_length: int

    def check(self, item: FallbackPurposePlan) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackPurposePlanRequiredOwnerTeamRule:
    message: str

    def check(self, item: FallbackPurposePlan) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackPurposePlanVisibleGuardRule:
    limit: float

    def check(self, item: FallbackPurposePlan) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class FallbackPurposePlanValidator:
    """Runs every rule of a fallback purpose plan."""

    rules: list[FallbackPurposePlanRule]

    def validate(self, item: FallbackPurposePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackPurposePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackPurposePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_purpose_plan_validator() -> FallbackPurposePlanValidator:
    return FallbackPurposePlanValidator(
        rules=[FallbackPurposePlanOwnerTeamLengthRule(max_length=255), FallbackPurposePlanRequiredOwnerTeamRule(message="fallback purpose plan needs an entry"), FallbackPurposePlanVisibleGuardRule(limit=9.5)],
    )


class FallbackPurposePlanStore(Protocol):
    """Keeps fallback purpose plans by code."""

    def find(self, code: str) -> FallbackPurposePlan | None: ...

    def save(self, item: FallbackPurposePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackPurposePlan]: ...


@dataclass
class MemoryFallbackPurposePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackPurposePlan]
    order: list[str]

    def find(self, code: str) -> FallbackPurposePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackPurposePlan) -> None:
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

    def list(self) -> list[FallbackPurposePlan]:
        out: list[FallbackPurposePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_purpose_plan_store() -> FallbackPurposePlanStore:
    return MemoryFallbackPurposePlanStore(items={}, order=[])


@dataclass
class CachedFallbackPurposePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackPurposePlanStore
    entries: dict[str, FallbackPurposePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackPurposePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackPurposePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackPurposePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackPurposePlan]:
        return self.inner.list()


def new_cached_fallback_purpose_plan_store(
    inner: MemoryFallbackPurposePlanStore,
    ttl: int,
    clock: Clock,
) -> FallbackPurposePlanStore:
    return CachedFallbackPurposePlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackPurposePlanQuery:
    """Selects fallback purpose plans. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackPurposePlan) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackPurposePlan]) -> list[FallbackPurposePlan]:
        matched: list[FallbackPurposePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_purpose_plans(
    store: FallbackPurposePlanStore,
    query: FallbackPurposePlanQuery,
) -> list[FallbackPurposePlan]:
    return query.apply(store.list())


class FallbackPurposePlanStep(Protocol):
    """One step of the fallback purpose plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackPurposePlan, value: float) -> float: ...


@dataclass
class PercentFallbackPurposePlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackPurposePlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackPurposePlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackPurposePlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredFallbackPurposePlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackPurposePlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackPurposePlanEngine:
    """Runs the fallback purpose plan steps in order and keeps a trace of each."""

    steps: list[FallbackPurposePlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackPurposePlan) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[FallbackPurposePlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_purpose_plan_engine() -> FallbackPurposePlanEngine:
    return FallbackPurposePlanEngine(
        steps=[PercentFallbackPurposePlanAdjuster(percent=22.1), CapFallbackPurposePlanAdjuster(cap=11267.0), TieredFallbackPurposePlanAdjuster(bounds=[950.0, 5156.0, 6874.0], rates=[1.13, 1.14, 1.11])],
        trace=[],
        floor=2.5,
        ceiling=11526.7,
    )


@dataclass
class FallbackPurposePlanManager:
    """Moves fallback purpose plans through their life cycle and keeps a journal of what it did."""

    store: FallbackPurposePlanStore
    validator: FallbackPurposePlanValidator
    clock: Clock
    journal: list[str]
    engine: FallbackPurposePlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback purpose plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackPurposePlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback purpose plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackPurposePlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback purpose plan {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_purpose_plan_manager(store: FallbackPurposePlanStore, clock: Clock) -> FallbackPurposePlanManager:
    return FallbackPurposePlanManager(
        store=store,
        validator=default_fallback_purpose_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_purpose_plan_engine(),
    )


def merge_fallback_purpose_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_purpose_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_fallback_purpose_plan(score: float) -> str:
    """Names the band a fallback purpose plan score falls in."""
    if score < 40.1:
        return "critical"
    if score < 49.6:
        return "ok"
    if score < 71.0:
        return "elevated"
    if score < 99.4:
        return "watch"
    return "minimal"


def summarize_retention_checkpoints_for_plan(items: list[RetentionCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_fallback_purpose_plans_from_checkpoint(items: list[RetentionCheckpoint]) -> list[FallbackPurposePlan]:
    out: list[FallbackPurposePlan] = []
    for item in items:
        derived = new_fallback_purpose_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_fallback_purpose_plan(item: FallbackPurposePlan) -> str:
    return normalize_capped_retention_batch_code(item.code)
