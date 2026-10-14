"""Retention budgets: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.rule.consent_milestone import consent_milestone_bucket
from acme_data.domains.governance.consent.rule.manual_consent_rule import ManualConsentRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RetentionBudgetStatus(StrEnum):
    """Where a retention budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionBudget:
    """A retention budget. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    title: str
    duration_minutes: int
    updated_at: int
    discount: float
    owner_team: str
    ceiling: float
    score: float
    status: RetentionBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionBudgetStatus) -> bool:
        match self.status:
            case RetentionBudgetStatus.PROPOSED:
                return next_ == RetentionBudgetStatus.APPROVED
            case RetentionBudgetStatus.APPROVED:
                match next_:
                    case RetentionBudgetStatus.REJECTED | RetentionBudgetStatus.WITHDRAWN:
                        return True
                return False
            case RetentionBudgetStatus.REJECTED:
                match next_:
                    case RetentionBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_exposure(self) -> float:
        return round(self.ceiling + float(self.updated_at), 2)

    def copy(self) -> RetentionBudget:
        return RetentionBudget(
            code=self.code,
            name=self.name,
            margin=self.margin,
            title=self.title,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            discount=self.discount,
            owner_team=self.owner_team,
            ceiling=self.ceiling,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_retention_budget(code: str, name: str) -> RetentionBudget:
    """Starts a retention budget in status proposed."""
    return RetentionBudget(
        code=code,
        name=name,
        margin=0.0,
        title="",
        duration_minutes=0,
        updated_at=0,
        discount=0.0,
        owner_team="",
        ceiling=0.0,
        score=0.0,
        status=RetentionBudgetStatus.PROPOSED,
    )


class RetentionBudgetRule(Protocol):
    """A rule a retention budget must pass. Check returns its problems, or none."""

    def check(self, item: RetentionBudget) -> list[str]: ...


@dataclass
class RetentionBudgetRequiredNameRule:
    message: str

    def check(self, item: RetentionBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionBudgetRequiredTitleRule:
    message: str

    def check(self, item: RetentionBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionBudgetOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RetentionBudget) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionBudgetRequiredCodeRule:
    message: str

    def check(self, item: RetentionBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionBudgetValidator:
    """Runs every rule of a retention budget."""

    rules: list[RetentionBudgetRule]

    def validate(self, item: RetentionBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_budget_validator() -> RetentionBudgetValidator:
    return RetentionBudgetValidator(
        rules=[RetentionBudgetRequiredNameRule(message="retention budget needs an entry"), RetentionBudgetRequiredTitleRule(message="retention budget needs an entry"), RetentionBudgetOwnerTeamLengthRule(max_length=80), RetentionBudgetRequiredCodeRule(message="retention budget needs this field")],
    )


class RetentionBudgetStore(Protocol):
    """Keeps retention budgets by code."""

    def find(self, code: str) -> RetentionBudget | None: ...

    def save(self, item: RetentionBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionBudget]: ...


@dataclass
class MemoryRetentionBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionBudget]
    order: list[str]

    def find(self, code: str) -> RetentionBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionBudget) -> None:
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

    def list(self) -> list[RetentionBudget]:
        out: list[RetentionBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_budget_store() -> RetentionBudgetStore:
    return MemoryRetentionBudgetStore(items={}, order=[])


@dataclass
class CachedRetentionBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionBudgetStore
    entries: dict[str, RetentionBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionBudget]:
        return self.inner.list()


def new_cached_retention_budget_store(
    inner: MemoryRetentionBudgetStore,
    ttl: int,
    clock: Clock,
) -> RetentionBudgetStore:
    return CachedRetentionBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionBudgetQuery:
    """Selects retention budgets. Empty fields match all."""

    owner_team: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionBudget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionBudget]) -> list[RetentionBudget]:
        matched: list[RetentionBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_budgets(store: RetentionBudgetStore, query: RetentionBudgetQuery) -> list[RetentionBudget]:
    return query.apply(store.list())


class RetentionBudgetAdjuster(Protocol):
    """One step of the retention budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionBudget, value: float) -> float: ...


@dataclass
class TieredRetentionBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRetentionBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRetentionBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRetentionBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RetentionBudgetDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: RetentionBudget, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class RetentionBudgetEngine:
    """Runs the retention budget steps in order and keeps a trace of each."""

    steps: list[RetentionBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RetentionBudget) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[RetentionBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_retention_budget_engine(flags: Registry) -> RetentionBudgetEngine:
    return RetentionBudgetEngine(
        steps=[TieredRetentionBudgetAdjuster(bounds=[5202.0, 8905.0], rates=[0.97, 0.96]), CapRetentionBudgetAdjuster(cap=40166.0), PercentRetentionBudgetAdjuster(percent=-13.0), FlaggedRetentionBudgetAdjuster(flags=flags, flag="retention-budget-regional", percent=-3.5), RetentionBudgetDurationMinutesOffsetAdjuster(weight=1.43)],
        trace=[],
        floor=2.8,
        ceiling=55874.9,
    )


def retention_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_retention_budget(score: float) -> str:
    """Names the band a retention budget score falls in."""
    if score < 34.1:
        return "critical"
    if score < 80.6:
        return "high"
    return "minimal"


def summarize_manual_consent_rules_for_budget(items: list[ManualConsentRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_retention_budgets_from_rule(items: list[ManualConsentRule]) -> list[RetentionBudget]:
    out: list[RetentionBudget] = []
    for item in items:
        derived = new_retention_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_retention_budget(item: RetentionBudget) -> str:
    return consent_milestone_bucket(item.weighted_exposure())
