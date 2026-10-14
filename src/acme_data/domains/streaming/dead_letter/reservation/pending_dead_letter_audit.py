"""Pending dead letter audits: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.budget.partition_plan_metric import PartitionPlanMetric
from acme_data.domains.streaming.partition_plan.budget.regional_partition_plan_budget import (
    regional_partition_plan_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PendingDeadLetterAuditStatus(StrEnum):
    """Where a pending dead letter audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingDeadLetterAudit:
    """A pending dead letter audit as the dead letter team keeps it."""

    code: str
    name: str
    created_at: int
    score: float
    quantity: int
    archived: bool
    limit: int
    status: PendingDeadLetterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeadLetterAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingDeadLetterAuditStatus) -> bool:
        match self.status:
            case PendingDeadLetterAuditStatus.PLANNED:
                match next_:
                    case PendingDeadLetterAuditStatus.SCHEDULED:
                        return True
                return False
            case PendingDeadLetterAuditStatus.SCHEDULED:
                match next_:
                    case PendingDeadLetterAuditStatus.COMPLETED:
                        return True
                return False
            case PendingDeadLetterAuditStatus.IN_PROGRESS:
                return next_ == PendingDeadLetterAuditStatus.COMPLETED or next_ == PendingDeadLetterAuditStatus.CANCELLED
            case PendingDeadLetterAuditStatus.COMPLETED:
                return next_ == PendingDeadLetterAuditStatus.CANCELLED
        return False

    def move_to(self, next_: PendingDeadLetterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dead letter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'pending dead letter audit'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.score * float(self.limit), 2)

    def copy(self) -> PendingDeadLetterAudit:
        return PendingDeadLetterAudit(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            score=self.score,
            quantity=self.quantity,
            archived=self.archived,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_dead_letter_audit(code: str, name: str) -> PendingDeadLetterAudit:
    """Starts a pending dead letter audit in status planned."""
    return PendingDeadLetterAudit(
        code=code,
        name=name,
        created_at=0,
        score=0.0,
        quantity=0,
        archived=False,
        limit=0,
        status=PendingDeadLetterAuditStatus.PLANNED,
    )


class PendingDeadLetterAuditRule(Protocol):
    """A rule a pending dead letter audit must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeadLetterAudit) -> list[str]: ...


@dataclass
class PendingDeadLetterAuditCodeLengthRule:
    max_length: int

    def check(self, item: PendingDeadLetterAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeadLetterAuditNameLengthRule:
    max_length: int

    def check(self, item: PendingDeadLetterAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeadLetterAuditQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PendingDeadLetterAudit) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class PendingDeadLetterAuditRequiredNameRule:
    message: str

    def check(self, item: PendingDeadLetterAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterAuditRequiredCodeRule:
    message: str

    def check(self, item: PendingDeadLetterAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterAuditValidator:
    """Runs every rule of a pending dead letter audit."""

    rules: list[PendingDeadLetterAuditRule]

    def validate(self, item: PendingDeadLetterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDeadLetterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeadLetterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_dead_letter_audit_validator() -> PendingDeadLetterAuditValidator:
    return PendingDeadLetterAuditValidator(
        rules=[PendingDeadLetterAuditCodeLengthRule(max_length=32), PendingDeadLetterAuditNameLengthRule(max_length=1000), PendingDeadLetterAuditQuantityRangeRule(min=64, max=120), PendingDeadLetterAuditRequiredNameRule(message="pending dead letter audit needs an entry"), PendingDeadLetterAuditRequiredCodeRule(message="pending dead letter audit needs an entry")],
    )


class PendingDeadLetterAuditStore(Protocol):
    """Keeps pending dead letter audits by code."""

    def find(self, code: str) -> PendingDeadLetterAudit | None: ...

    def save(self, item: PendingDeadLetterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDeadLetterAudit]: ...


@dataclass
class MemoryPendingDeadLetterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDeadLetterAudit]
    order: list[str]

    def find(self, code: str) -> PendingDeadLetterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDeadLetterAudit) -> None:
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

    def list(self) -> list[PendingDeadLetterAudit]:
        out: list[PendingDeadLetterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_dead_letter_audit_store() -> PendingDeadLetterAuditStore:
    return MemoryPendingDeadLetterAuditStore(items={}, order=[])


@dataclass
class CachedPendingDeadLetterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDeadLetterAuditStore
    entries: dict[str, PendingDeadLetterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDeadLetterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDeadLetterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDeadLetterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDeadLetterAudit]:
        return self.inner.list()


def new_cached_pending_dead_letter_audit_store(
    inner: MemoryPendingDeadLetterAuditStore,
    ttl: int,
    clock: Clock,
) -> PendingDeadLetterAuditStore:
    return CachedPendingDeadLetterAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDeadLetterAuditQuery:
    """Selects pending dead letter audits. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDeadLetterAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDeadLetterAudit]) -> list[PendingDeadLetterAudit]:
        matched: list[PendingDeadLetterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_dead_letter_audits(
    store: PendingDeadLetterAuditStore,
    query: PendingDeadLetterAuditQuery,
) -> list[PendingDeadLetterAudit]:
    return query.apply(store.list())


class PendingDeadLetterAuditAdjuster(Protocol):
    """One step of the pending dead letter audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDeadLetterAudit, value: float) -> float: ...


@dataclass
class MinimumPendingDeadLetterAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingDeadLetterAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NamePendingDeadLetterAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingDeadLetterAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingDeadLetterAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingDeadLetterAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingDeadLetterAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDeadLetterAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingDeadLetterAuditEngine:
    """Runs the pending dead letter audit steps in order and keeps a trace of each."""

    steps: list[PendingDeadLetterAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingDeadLetterAudit) -> float:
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

    def evaluate_all(self, items: list[PendingDeadLetterAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_dead_letter_audit_engine(flags: Registry) -> PendingDeadLetterAuditEngine:
    return PendingDeadLetterAuditEngine(
        steps=[MinimumPendingDeadLetterAuditAdjuster(minimum=40.4), NamePendingDeadLetterAuditAdjuster(factors={"central": 1.0}), FlaggedPendingDeadLetterAuditAdjuster(flags=flags, flag="pending-dead-letter-audit-default", percent=7.0), CapPendingDeadLetterAuditAdjuster(cap=44697.0)],
        trace=[],
        floor=0.5,
        ceiling=5039.1,
    )


@dataclass
class PendingDeadLetterAuditView:
    """How screens and exports show a pending dead letter audit."""

    code: str
    name: str
    created_at_text: str
    score: str
    quantity: str
    archived_text: str
    limit_text: str
    status_label: str


def to_pending_dead_letter_audit_view(item: PendingDeadLetterAudit) -> PendingDeadLetterAuditView:
    return PendingDeadLetterAuditView(
        code=truncate(item.code, 120),
        name=item.name,
        created_at_text=str(item.created_at),
        score=format(item.score, ".2f"),
        quantity=str(item.quantity),
        archived_text=f"{item.archived}",
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_pending_dead_letter_audit_views(items: list[PendingDeadLetterAudit]) -> list[PendingDeadLetterAuditView]:
    views: list[PendingDeadLetterAuditView] = []
    for item in items:
        views.append(to_pending_dead_letter_audit_view(item))
    return views


def sum_pending_dead_letter_audit_view(view: PendingDeadLetterAuditView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_score = float(view.score)
    parsed_quantity = int(view.quantity)
    return float(parsed_created_at) + parsed_score + float(parsed_quantity)


def merge_pending_dead_letter_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_dead_letter_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_dead_letter_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_partition_plan_metrics_for_audit(items: list[PartitionPlanMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_pending_dead_letter_audits_from_metric(items: list[PartitionPlanMetric]) -> list[PendingDeadLetterAudit]:
    out: list[PendingDeadLetterAudit] = []
    for item in items:
        derived = new_pending_dead_letter_audit(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_pending_dead_letter_audit(item: PendingDeadLetterAudit) -> str:
    return regional_partition_plan_budget_bucket(item.effective_volume())
