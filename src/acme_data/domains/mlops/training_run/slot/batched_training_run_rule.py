"""Batched training run rules: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.plan.rollback_plan import RollbackPlan, rollback_plan_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedTrainingRunRuleStatus(StrEnum):
    """Where a batched training run rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedTrainingRunRule:
    """A batched training run rule. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    column: str
    sequence: int
    minimum: float
    drift: float
    status: BatchedTrainingRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTrainingRunRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedTrainingRunRuleStatus) -> bool:
        match self.status:
            case BatchedTrainingRunRuleStatus.PROPOSED:
                match next_:
                    case BatchedTrainingRunRuleStatus.APPROVED | BatchedTrainingRunRuleStatus.REJECTED:
                        return True
                return False
            case BatchedTrainingRunRuleStatus.APPROVED:
                match next_:
                    case BatchedTrainingRunRuleStatus.REJECTED:
                        return True
                return False
            case BatchedTrainingRunRuleStatus.REJECTED:
                return next_ == BatchedTrainingRunRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedTrainingRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched training run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.sequence) * self.minimum, 2)

    def copy(self) -> BatchedTrainingRunRule:
        return BatchedTrainingRunRule(
            code=self.code,
            label=self.label,
            approved=self.approved,
            column=self.column,
            sequence=self.sequence,
            minimum=self.minimum,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_training_run_rule(code: str, label: str) -> BatchedTrainingRunRule:
    """Starts a batched training run rule in status proposed."""
    return BatchedTrainingRunRule(
        code=code,
        label=label,
        approved=False,
        column="",
        sequence=0,
        minimum=0.0,
        drift=0.0,
        status=BatchedTrainingRunRuleStatus.PROPOSED,
    )


class BatchedTrainingRunRuleStore(Protocol):
    """Keeps batched training run rules by code."""

    def find(self, code: str) -> BatchedTrainingRunRule | None: ...

    def save(self, item: BatchedTrainingRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTrainingRunRule]: ...


@dataclass
class MemoryBatchedTrainingRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTrainingRunRule]
    order: list[str]

    def find(self, code: str) -> BatchedTrainingRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTrainingRunRule) -> None:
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

    def list(self) -> list[BatchedTrainingRunRule]:
        out: list[BatchedTrainingRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_training_run_rule_store() -> BatchedTrainingRunRuleStore:
    return MemoryBatchedTrainingRunRuleStore(items={}, order=[])


@dataclass
class CachedBatchedTrainingRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTrainingRunRuleStore
    entries: dict[str, BatchedTrainingRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTrainingRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTrainingRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTrainingRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTrainingRunRule]:
        return self.inner.list()


def new_cached_batched_training_run_rule_store(
    inner: MemoryBatchedTrainingRunRuleStore,
    ttl: int,
    clock: Clock,
) -> BatchedTrainingRunRuleStore:
    return CachedBatchedTrainingRunRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTrainingRunRuleQuery:
    """Selects batched training run rules. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTrainingRunRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTrainingRunRule]) -> list[BatchedTrainingRunRule]:
        matched: list[BatchedTrainingRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_training_run_rules(
    store: BatchedTrainingRunRuleStore,
    query: BatchedTrainingRunRuleQuery,
) -> list[BatchedTrainingRunRule]:
    return query.apply(store.list())


def probe_batched_training_run_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-training-run-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_training_run_rule(score: float) -> str:
    """Names the band a batched training run rule score falls in."""
    if score < 31.4:
        return "minimal"
    if score < 46.2:
        return "ok"
    if score < 69.6:
        return "high"
    if score < 85.8:
        return "medium"
    return "watch"


def summarize_rollback_plans_for_rule(items: list[RollbackPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_batched_training_run_rules_from_plan(items: list[RollbackPlan]) -> list[BatchedTrainingRunRule]:
    out: list[BatchedTrainingRunRule] = []
    for item in items:
        derived = new_batched_training_run_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_batched_training_run_rule(item: BatchedTrainingRunRule) -> float:
    return rollback_plan_weight(7, True)
