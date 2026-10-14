"""Partition plan rollups: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.score.schema_proposal import SchemaProposal
from acme_data.domains.streaming.schema.score.schema_score import schema_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class PartitionPlanRollupStatus(StrEnum):
    """Where a partition plan rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PartitionPlanRollup:
    """The record of a partition plan rollup and its current status."""

    code: str
    title: str
    external_ref: str
    job_id: str
    ends_at: int
    visible: bool
    partition: str
    quantity: int
    status: PartitionPlanRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanRollupStatus) -> bool:
        match self.status:
            case PartitionPlanRollupStatus.NEW:
                match next_:
                    case PartitionPlanRollupStatus.QUEUED | PartitionPlanRollupStatus.RUNNING:
                        return True
                return False
            case PartitionPlanRollupStatus.QUEUED:
                match next_:
                    case PartitionPlanRollupStatus.RUNNING | PartitionPlanRollupStatus.FAILED:
                        return True
                return False
            case PartitionPlanRollupStatus.RUNNING:
                match next_:
                    case PartitionPlanRollupStatus.DONE | PartitionPlanRollupStatus.FAILED:
                        return True
                return False
            case PartitionPlanRollupStatus.DONE:
                match next_:
                    case PartitionPlanRollupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'partition plan rollup'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.quantity) + float(self.ends_at), 2)

    def copy(self) -> PartitionPlanRollup:
        return PartitionPlanRollup(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            job_id=self.job_id,
            ends_at=self.ends_at,
            visible=self.visible,
            partition=self.partition,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_rollup(code: str, title: str) -> PartitionPlanRollup:
    """Starts a partition plan rollup in status new."""
    return PartitionPlanRollup(
        code=code,
        title=title,
        external_ref="",
        job_id="",
        ends_at=0,
        visible=False,
        partition="",
        quantity=0,
        status=PartitionPlanRollupStatus.NEW,
    )


class PartitionPlanRollupRule(Protocol):
    """A rule a partition plan rollup must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanRollup) -> list[str]: ...


@dataclass
class PartitionPlanRollupVisibleGuardRule:
    limit: int

    def check(self, item: PartitionPlanRollup) -> list[str]:
        if item.visible and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class PartitionPlanRollupRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanRollupAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: PartitionPlanRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is above maximum"]
        return []


@dataclass
class PartitionPlanRollupJobIdLengthRule:
    max_length: int

    def check(self, item: PartitionPlanRollup) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanRollupRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanRollupValidator:
    """Runs every rule of a partition plan rollup."""

    rules: list[PartitionPlanRollupRule]

    def validate(self, item: PartitionPlanRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_rollup_validator() -> PartitionPlanRollupValidator:
    return PartitionPlanRollupValidator(
        rules=[PartitionPlanRollupVisibleGuardRule(limit=255), PartitionPlanRollupRequiredTitleRule(message="partition plan rollup needs an entry"), PartitionPlanRollupAllowedJobIdRule(allowed=["pending", "capped", "primary"]), PartitionPlanRollupJobIdLengthRule(max_length=80), PartitionPlanRollupRequiredCodeRule(message="partition plan rollup needs a value")],
    )


class PartitionPlanRollupStore(Protocol):
    """Keeps partition plan rollups by code."""

    def find(self, code: str) -> PartitionPlanRollup | None: ...

    def save(self, item: PartitionPlanRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanRollup]: ...


@dataclass
class MemoryPartitionPlanRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanRollup]
    order: list[str]

    def find(self, code: str) -> PartitionPlanRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanRollup) -> None:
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

    def list(self) -> list[PartitionPlanRollup]:
        out: list[PartitionPlanRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_rollup_store() -> PartitionPlanRollupStore:
    return MemoryPartitionPlanRollupStore(items={}, order=[])


@dataclass
class CachedPartitionPlanRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanRollupStore
    entries: dict[str, PartitionPlanRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanRollup]:
        return self.inner.list()


def new_cached_partition_plan_rollup_store(
    inner: MemoryPartitionPlanRollupStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanRollupStore:
    return CachedPartitionPlanRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanRollupQuery:
    """Selects partition plan rollups. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanRollup]) -> list[PartitionPlanRollup]:
        matched: list[PartitionPlanRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_rollups(
    store: PartitionPlanRollupStore,
    query: PartitionPlanRollupQuery,
) -> list[PartitionPlanRollup]:
    return query.apply(store.list())


@dataclass
class PartitionPlanRollupView:
    """How screens and exports show a partition plan rollup."""

    code: str
    title: str
    external_ref_text: str
    job_id: str
    ends_at_text: str
    visible: str
    partition: str
    quantity: str
    status_label: str


def to_partition_plan_rollup_view(item: PartitionPlanRollup) -> PartitionPlanRollupView:
    return PartitionPlanRollupView(
        code=truncate(item.code, 80),
        title=item.title,
        external_ref_text=item.external_ref,
        job_id=truncate(item.job_id, 40),
        ends_at_text=str(item.ends_at),
        visible=f"{item.visible}",
        partition=item.partition,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_rollup_views(items: list[PartitionPlanRollup]) -> list[PartitionPlanRollupView]:
    views: list[PartitionPlanRollupView] = []
    for item in items:
        views.append(to_partition_plan_rollup_view(item))
    return views


def sum_partition_plan_rollup_view(view: PartitionPlanRollupView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_ends_at) + float(parsed_quantity)


@dataclass
class PartitionPlanRollupWorkflow:
    """Moves partition plan rollups through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanRollupStore
    validator: PartitionPlanRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanRollupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanRollupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_partition_plan_rollup_workflow(
    store: PartitionPlanRollupStore,
    clock: Clock,
) -> PartitionPlanRollupWorkflow:
    return PartitionPlanRollupWorkflow(
        store=store,
        validator=default_partition_plan_rollup_validator(),
        clock=clock,
        journal=[],
    )


def partition_plan_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def partition_plan_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18781.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18781.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_schema_proposals_for_rollup(items: list[SchemaProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_partition_plan_rollups_from_proposal(items: list[SchemaProposal]) -> list[PartitionPlanRollup]:
    out: list[PartitionPlanRollup] = []
    for item in items:
        derived = new_partition_plan_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_partition_plan_rollup(item: PartitionPlanRollup) -> float:
    return schema_score_weight(3, True)
