"""Regional rollback milestones: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.legacy_rollback_draft.batched_rollback_draft import BatchedRollbackDraft
from acme_data.domains.mlops.rollback.legacy_rollback_draft.default_rollback_snapshot import (
    default_rollback_snapshot_weight,
)
from acme_data.domains.mlops.shadow.forecast.capped_shadow_plan import CappedShadowPlan
from acme_data.domains.mlops.shadow.forecast.lenient_shadow_forecast import classify_lenient_shadow_forecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalRollbackMilestoneStatus(StrEnum):
    """Where a regional rollback milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalRollbackMilestone:
    """A regional rollback milestone as the rollback team keeps it."""

    code: str
    name: str
    updated_at: int
    external_ref: str
    pinned: bool
    status: RegionalRollbackMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRollbackMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalRollbackMilestoneStatus) -> bool:
        match self.status:
            case RegionalRollbackMilestoneStatus.PROPOSED:
                match next_:
                    case RegionalRollbackMilestoneStatus.REJECTED:
                        return True
                return False
            case RegionalRollbackMilestoneStatus.APPROVED:
                return next_ == RegionalRollbackMilestoneStatus.REJECTED or next_ == RegionalRollbackMilestoneStatus.WITHDRAWN
            case RegionalRollbackMilestoneStatus.REJECTED:
                return next_ == RegionalRollbackMilestoneStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalRollbackMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rollback milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'regional rollback milestone'} {self.code}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> RegionalRollbackMilestone:
        return RegionalRollbackMilestone(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            external_ref=self.external_ref,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_rollback_milestone(code: str, name: str) -> RegionalRollbackMilestone:
    """Starts a regional rollback milestone in status proposed."""
    return RegionalRollbackMilestone(
        code=code,
        name=name,
        updated_at=0,
        external_ref="",
        pinned=False,
        status=RegionalRollbackMilestoneStatus.PROPOSED,
    )


class RegionalRollbackMilestoneRule(Protocol):
    """A rule a regional rollback milestone must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRollbackMilestone) -> list[str]: ...


@dataclass
class RegionalRollbackMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: RegionalRollbackMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRollbackMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: RegionalRollbackMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalRollbackMilestoneNameLengthRule:
    max_length: int

    def check(self, item: RegionalRollbackMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRollbackMilestoneValidator:
    """Runs every rule of a regional rollback milestone."""

    rules: list[RegionalRollbackMilestoneRule]

    def validate(self, item: RegionalRollbackMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalRollbackMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRollbackMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rollback_milestone_validator() -> RegionalRollbackMilestoneValidator:
    return RegionalRollbackMilestoneValidator(
        rules=[RegionalRollbackMilestoneCodeLengthRule(max_length=255), RegionalRollbackMilestoneCodePrefixRule(prefix="ACM"), RegionalRollbackMilestoneNameLengthRule(max_length=86400)],
    )


class RegionalRollbackMilestoneStore(Protocol):
    """Keeps regional rollback milestones by code."""

    def find(self, code: str) -> RegionalRollbackMilestone | None: ...

    def save(self, item: RegionalRollbackMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRollbackMilestone]: ...


@dataclass
class MemoryRegionalRollbackMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRollbackMilestone]
    order: list[str]

    def find(self, code: str) -> RegionalRollbackMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRollbackMilestone) -> None:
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

    def list(self) -> list[RegionalRollbackMilestone]:
        out: list[RegionalRollbackMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_rollback_milestone_store() -> RegionalRollbackMilestoneStore:
    return MemoryRegionalRollbackMilestoneStore(items={}, order=[])


@dataclass
class CachedRegionalRollbackMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRollbackMilestoneStore
    entries: dict[str, RegionalRollbackMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRollbackMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRollbackMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRollbackMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRollbackMilestone]:
        return self.inner.list()


def new_cached_regional_rollback_milestone_store(
    inner: MemoryRegionalRollbackMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RegionalRollbackMilestoneStore:
    return CachedRegionalRollbackMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRollbackMilestoneQuery:
    """Selects regional rollback milestones. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRollbackMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRollbackMilestone]) -> list[RegionalRollbackMilestone]:
        matched: list[RegionalRollbackMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_rollback_milestones(
    store: RegionalRollbackMilestoneStore,
    query: RegionalRollbackMilestoneQuery,
) -> list[RegionalRollbackMilestone]:
    return query.apply(store.list())


@dataclass
class RegionalRollbackMilestoneView:
    """How screens and exports show a regional rollback milestone."""

    code_text: str
    name: str
    updated_at: str
    external_ref: str
    pinned: str
    status_label: str


def to_regional_rollback_milestone_view(item: RegionalRollbackMilestone) -> RegionalRollbackMilestoneView:
    return RegionalRollbackMilestoneView(
        code_text=item.code,
        name=item.name,
        updated_at=str(item.updated_at),
        external_ref=item.external_ref,
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_rollback_milestone_views(
    items: list[RegionalRollbackMilestone],
) -> list[RegionalRollbackMilestoneView]:
    views: list[RegionalRollbackMilestoneView] = []
    for item in items:
        views.append(to_regional_rollback_milestone_view(item))
    return views


def sum_regional_rollback_milestone_view(view: RegionalRollbackMilestoneView) -> float:
    parsed_updated_at = int(view.updated_at)
    return float(parsed_updated_at)


def regional_rollback_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_regional_rollback_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-rollback-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_rollback_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11050.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11050.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_rollback_drafts_for_milestone(items: list[BatchedRollbackDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_regional_rollback_milestones_from_draft(
    items: list[BatchedRollbackDraft],
) -> list[RegionalRollbackMilestone]:
    out: list[RegionalRollbackMilestone] = []
    for item in items:
        derived = new_regional_rollback_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_regional_rollback_milestone(item: RegionalRollbackMilestone) -> float:
    return default_rollback_snapshot_weight(4, True)


def summarize_capped_shadow_plans_for_milestone(items: list[CappedShadowPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_regional_rollback_milestones_from_plan(items: list[CappedShadowPlan]) -> list[RegionalRollbackMilestone]:
    out: list[RegionalRollbackMilestone] = []
    for item in items:
        derived = new_regional_rollback_milestone(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_regional_rollback_milestone(item: RegionalRollbackMilestone) -> str:
    return classify_lenient_shadow_forecast(item.measured_value())
