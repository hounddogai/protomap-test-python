"""Pending retention plans: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.default_purpose_target.manual_purpose_rule import ManualPurposeRule
from acme_data.domains.governance.purpose.default_purpose_target.purpose_entry import purpose_entry_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PendingRetentionPlanStatus(StrEnum):
    """Where a pending retention plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingRetentionPlan:
    """One pending retention plan, with what the planners need to act on it."""

    code: str
    name: str
    capacity: int
    rate: float
    title: str
    status: PendingRetentionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRetentionPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingRetentionPlanStatus) -> bool:
        match self.status:
            case PendingRetentionPlanStatus.CREATED:
                match next_:
                    case PendingRetentionPlanStatus.PUBLISHED | PendingRetentionPlanStatus.RETIRED:
                        return True
                return False
            case PendingRetentionPlanStatus.VALIDATED:
                match next_:
                    case PendingRetentionPlanStatus.RETIRED:
                        return True
                return False
            case PendingRetentionPlanStatus.PUBLISHED:
                match next_:
                    case PendingRetentionPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingRetentionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending retention plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(self.rate * float(self.capacity), 2)

    def copy(self) -> PendingRetentionPlan:
        return PendingRetentionPlan(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            rate=self.rate,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_retention_plan(code: str, name: str) -> PendingRetentionPlan:
    """Starts a pending retention plan in status created."""
    return PendingRetentionPlan(
        code=code,
        name=name,
        capacity=0,
        rate=0.0,
        title="",
        status=PendingRetentionPlanStatus.CREATED,
    )


class PendingRetentionPlanRule(Protocol):
    """A rule a pending retention plan must pass. Check returns its problems, or none."""

    def check(self, item: PendingRetentionPlan) -> list[str]: ...


@dataclass
class PendingRetentionPlanRequiredCodeRule:
    message: str

    def check(self, item: PendingRetentionPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRetentionPlanNameLengthRule:
    max_length: int

    def check(self, item: PendingRetentionPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRetentionPlanRequiredNameRule:
    message: str

    def check(self, item: PendingRetentionPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRetentionPlanValidator:
    """Runs every rule of a pending retention plan."""

    rules: list[PendingRetentionPlanRule]

    def validate(self, item: PendingRetentionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingRetentionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRetentionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_retention_plan_validator() -> PendingRetentionPlanValidator:
    return PendingRetentionPlanValidator(
        rules=[PendingRetentionPlanRequiredCodeRule(message="pending retention plan needs a value"), PendingRetentionPlanNameLengthRule(max_length=1000), PendingRetentionPlanRequiredNameRule(message="pending retention plan needs this field")],
    )


class PendingRetentionPlanStore(Protocol):
    """Keeps pending retention plans by code."""

    def find(self, code: str) -> PendingRetentionPlan | None: ...

    def save(self, item: PendingRetentionPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingRetentionPlan]: ...


@dataclass
class MemoryPendingRetentionPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingRetentionPlan]
    order: list[str]

    def find(self, code: str) -> PendingRetentionPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingRetentionPlan) -> None:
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

    def list(self) -> list[PendingRetentionPlan]:
        out: list[PendingRetentionPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_retention_plan_store() -> PendingRetentionPlanStore:
    return MemoryPendingRetentionPlanStore(items={}, order=[])


@dataclass
class CachedPendingRetentionPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingRetentionPlanStore
    entries: dict[str, PendingRetentionPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingRetentionPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingRetentionPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingRetentionPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingRetentionPlan]:
        return self.inner.list()


def new_cached_pending_retention_plan_store(
    inner: MemoryPendingRetentionPlanStore,
    ttl: int,
    clock: Clock,
) -> PendingRetentionPlanStore:
    return CachedPendingRetentionPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingRetentionPlanQuery:
    """Selects pending retention plans. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingRetentionPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingRetentionPlan]) -> list[PendingRetentionPlan]:
        matched: list[PendingRetentionPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_retention_plans(
    store: PendingRetentionPlanStore,
    query: PendingRetentionPlanQuery,
) -> list[PendingRetentionPlan]:
    return query.apply(store.list())


@dataclass
class PendingRetentionPlanDesk:
    """Moves pending retention plans through their life cycle and keeps a journal of what it did."""

    store: PendingRetentionPlanStore
    validator: PendingRetentionPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending retention plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingRetentionPlanStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending retention plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingRetentionPlanStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_pending_retention_plan_desk(store: PendingRetentionPlanStore, clock: Clock) -> PendingRetentionPlanDesk:
    return PendingRetentionPlanDesk(
        store=store,
        validator=default_pending_retention_plan_validator(),
        clock=clock,
        journal=[],
    )


def pending_retention_plan_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_pending_retention_plan_code(code: str) -> str:
    """Puts a pending retention plan code in its canonical PRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRP-"):
        return clean
    return f"PRP-{clean.replace(' ', '-')}"


def pending_retention_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_manual_purpose_rules_for_plan(items: list[ManualPurposeRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_pending_retention_plans_from_rule(items: list[ManualPurposeRule]) -> list[PendingRetentionPlan]:
    out: list[PendingRetentionPlan] = []
    for item in items:
        derived = new_pending_retention_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_pending_retention_plan(item: PendingRetentionPlan) -> float:
    return purpose_entry_weight(5, True)
