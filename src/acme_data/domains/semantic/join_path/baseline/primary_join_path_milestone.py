"""Primary join path milestones: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.override_item.legacy_query_plan_metric import LegacyQueryPlanMetric
from acme_data.domains.semantic.query_plan.override_item.lenient_query_plan_ledger import (
    classify_lenient_query_plan_ledger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class PrimaryJoinPathMilestoneStatus(StrEnum):
    """Where a primary join path milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryJoinPathMilestone:
    """A primary join path milestone. Its code is unique within a tenant."""

    code: str
    label: str
    phone: str
    freshness_hours: int
    weight: float
    dataset_id: str
    reviewer: str
    updated_at: int
    contact_email: str
    window_days: int
    notes: str
    status: PrimaryJoinPathMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryJoinPathMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryJoinPathMilestoneStatus) -> bool:
        match self.status:
            case PrimaryJoinPathMilestoneStatus.CREATED:
                match next_:
                    case PrimaryJoinPathMilestoneStatus.RETIRED:
                        return True
                return False
            case PrimaryJoinPathMilestoneStatus.VALIDATED:
                match next_:
                    case PrimaryJoinPathMilestoneStatus.RETIRED:
                        return True
                return False
            case PrimaryJoinPathMilestoneStatus.PUBLISHED:
                return next_ == PrimaryJoinPathMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryJoinPathMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary join path milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary join path milestone'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.updated_at), 2)

    def copy(self) -> PrimaryJoinPathMilestone:
        return PrimaryJoinPathMilestone(
            code=self.code,
            label=self.label,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            weight=self.weight,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            updated_at=self.updated_at,
            contact_email=self.contact_email,
            window_days=self.window_days,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_join_path_milestone(code: str, label: str) -> PrimaryJoinPathMilestone:
    """Starts a primary join path milestone in status created."""
    return PrimaryJoinPathMilestone(
        code=code,
        label=label,
        phone="",
        freshness_hours=0,
        weight=0.0,
        dataset_id="",
        reviewer="",
        updated_at=0,
        contact_email="",
        window_days=0,
        notes="",
        status=PrimaryJoinPathMilestoneStatus.CREATED,
    )


class PrimaryJoinPathMilestoneRule(Protocol):
    """A rule a primary join path milestone must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryJoinPathMilestone) -> list[str]: ...


@dataclass
class PrimaryJoinPathMilestoneAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: PrimaryJoinPathMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is above maximum"]
        return []


@dataclass
class PrimaryJoinPathMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryJoinPathMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryJoinPathMilestoneUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryJoinPathMilestone) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryJoinPathMilestoneValidator:
    """Runs every rule of a primary join path milestone."""

    rules: list[PrimaryJoinPathMilestoneRule]

    def validate(self, item: PrimaryJoinPathMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryJoinPathMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryJoinPathMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_join_path_milestone_validator() -> PrimaryJoinPathMilestoneValidator:
    return PrimaryJoinPathMilestoneValidator(
        rules=[PrimaryJoinPathMilestoneAllowedReviewerRule(allowed=[]), PrimaryJoinPathMilestoneLabelLengthRule(max_length=86400), PrimaryJoinPathMilestoneUpdatedAtRangeRule(min=255, max=3600)],
    )


class PrimaryJoinPathMilestoneStore(Protocol):
    """Keeps primary join path milestones by code."""

    def find(self, code: str) -> PrimaryJoinPathMilestone | None: ...

    def save(self, item: PrimaryJoinPathMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryJoinPathMilestone]: ...


@dataclass
class MemoryPrimaryJoinPathMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryJoinPathMilestone]
    order: list[str]

    def find(self, code: str) -> PrimaryJoinPathMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryJoinPathMilestone) -> None:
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

    def list(self) -> list[PrimaryJoinPathMilestone]:
        out: list[PrimaryJoinPathMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_join_path_milestone_store() -> PrimaryJoinPathMilestoneStore:
    return MemoryPrimaryJoinPathMilestoneStore(items={}, order=[])


@dataclass
class CachedPrimaryJoinPathMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryJoinPathMilestoneStore
    entries: dict[str, PrimaryJoinPathMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryJoinPathMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryJoinPathMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryJoinPathMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryJoinPathMilestone]:
        return self.inner.list()


def new_cached_primary_join_path_milestone_store(
    inner: MemoryPrimaryJoinPathMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PrimaryJoinPathMilestoneStore:
    return CachedPrimaryJoinPathMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryJoinPathMilestoneQuery:
    """Selects primary join path milestones. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryJoinPathMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryJoinPathMilestone]) -> list[PrimaryJoinPathMilestone]:
        matched: list[PrimaryJoinPathMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_join_path_milestones(
    store: PrimaryJoinPathMilestoneStore,
    query: PrimaryJoinPathMilestoneQuery,
) -> list[PrimaryJoinPathMilestone]:
    return query.apply(store.list())


@dataclass
class PrimaryJoinPathMilestoneService:
    """Moves primary join path milestones through their life cycle and keeps a journal of what it did."""

    store: PrimaryJoinPathMilestoneStore
    validator: PrimaryJoinPathMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary join path milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryJoinPathMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary join path milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryJoinPathMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_primary_join_path_milestone_service(
    store: PrimaryJoinPathMilestoneStore,
    clock: Clock,
) -> PrimaryJoinPathMilestoneService:
    return PrimaryJoinPathMilestoneService(
        store=store,
        validator=default_primary_join_path_milestone_validator(),
        clock=clock,
        journal=[],
    )


def primary_join_path_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23896.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23896.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_join_path_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_legacy_query_plan_metrics_for_milestone(items: list[LegacyQueryPlanMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_join_path_milestones_from_metric(
    items: list[LegacyQueryPlanMetric],
) -> list[PrimaryJoinPathMilestone]:
    out: list[PrimaryJoinPathMilestone] = []
    for item in items:
        derived = new_primary_join_path_milestone(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_primary_join_path_milestone(item: PrimaryJoinPathMilestone) -> str:
    return classify_lenient_query_plan_ledger(item.effective_load())
