"""Batched deployment groups: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedDeploymentGroupStatus(StrEnum):
    """Where a batched deployment group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedDeploymentGroup:
    """One batched deployment group, with what the planners need to act on it."""

    code: str
    title: str
    discount: float
    name: str
    owner_id: str
    status: BatchedDeploymentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDeploymentGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedDeploymentGroupStatus) -> bool:
        match self.status:
            case BatchedDeploymentGroupStatus.DRAFT:
                match next_:
                    case BatchedDeploymentGroupStatus.PENDING:
                        return True
                return False
            case BatchedDeploymentGroupStatus.PENDING:
                match next_:
                    case BatchedDeploymentGroupStatus.CLOSED:
                        return True
                return False
            case BatchedDeploymentGroupStatus.ACTIVE:
                return next_ == BatchedDeploymentGroupStatus.CLOSED
            case BatchedDeploymentGroupStatus.SUSPENDED:
                match next_:
                    case BatchedDeploymentGroupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedDeploymentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched deployment group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched deployment group'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> BatchedDeploymentGroup:
        return BatchedDeploymentGroup(
            code=self.code,
            title=self.title,
            discount=self.discount,
            name=self.name,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_deployment_group(code: str, title: str) -> BatchedDeploymentGroup:
    """Starts a batched deployment group in status draft."""
    return BatchedDeploymentGroup(
        code=code,
        title=title,
        discount=0.0,
        name="",
        owner_id="",
        status=BatchedDeploymentGroupStatus.DRAFT,
    )


class BatchedDeploymentGroupRule(Protocol):
    """A rule a batched deployment group must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDeploymentGroup) -> list[str]: ...


@dataclass
class BatchedDeploymentGroupNameLengthRule:
    max_length: int

    def check(self, item: BatchedDeploymentGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDeploymentGroupRequiredCodeRule:
    message: str

    def check(self, item: BatchedDeploymentGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentGroupRequiredTitleRule:
    message: str

    def check(self, item: BatchedDeploymentGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentGroupRequiredOwnerIdRule:
    message: str

    def check(self, item: BatchedDeploymentGroup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentGroupValidator:
    """Runs every rule of a batched deployment group."""

    rules: list[BatchedDeploymentGroupRule]

    def validate(self, item: BatchedDeploymentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDeploymentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDeploymentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_deployment_group_validator() -> BatchedDeploymentGroupValidator:
    return BatchedDeploymentGroupValidator(
        rules=[BatchedDeploymentGroupNameLengthRule(max_length=80), BatchedDeploymentGroupRequiredCodeRule(message="batched deployment group needs this field"), BatchedDeploymentGroupRequiredTitleRule(message="batched deployment group needs a value"), BatchedDeploymentGroupRequiredOwnerIdRule(message="batched deployment group needs an entry")],
    )


class BatchedDeploymentGroupStore(Protocol):
    """Keeps batched deployment groups by code."""

    def find(self, code: str) -> BatchedDeploymentGroup | None: ...

    def save(self, item: BatchedDeploymentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDeploymentGroup]: ...


@dataclass
class MemoryBatchedDeploymentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDeploymentGroup]
    order: list[str]

    def find(self, code: str) -> BatchedDeploymentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDeploymentGroup) -> None:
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

    def list(self) -> list[BatchedDeploymentGroup]:
        out: list[BatchedDeploymentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_deployment_group_store() -> BatchedDeploymentGroupStore:
    return MemoryBatchedDeploymentGroupStore(items={}, order=[])


@dataclass
class CachedBatchedDeploymentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDeploymentGroupStore
    entries: dict[str, BatchedDeploymentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDeploymentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDeploymentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDeploymentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDeploymentGroup]:
        return self.inner.list()


def new_cached_batched_deployment_group_store(
    inner: MemoryBatchedDeploymentGroupStore,
    ttl: int,
    clock: Clock,
) -> BatchedDeploymentGroupStore:
    return CachedBatchedDeploymentGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDeploymentGroupQuery:
    """Selects batched deployment groups. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDeploymentGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDeploymentGroup]) -> list[BatchedDeploymentGroup]:
        matched: list[BatchedDeploymentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_deployment_groups(
    store: BatchedDeploymentGroupStore,
    query: BatchedDeploymentGroupQuery,
) -> list[BatchedDeploymentGroup]:
    return query.apply(store.list())


@dataclass
class BatchedDeploymentGroupView:
    """How screens and exports show a batched deployment group."""

    code: str
    title: str
    discount: str
    name: str
    owner_id: str
    status_label: str


def to_batched_deployment_group_view(item: BatchedDeploymentGroup) -> BatchedDeploymentGroupView:
    return BatchedDeploymentGroupView(
        code=item.code,
        title=item.title,
        discount=format(item.discount, ".2f"),
        name=item.name,
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_batched_deployment_group_views(items: list[BatchedDeploymentGroup]) -> list[BatchedDeploymentGroupView]:
    views: list[BatchedDeploymentGroupView] = []
    for item in items:
        views.append(to_batched_deployment_group_view(item))
    return views


def sum_batched_deployment_group_view(view: BatchedDeploymentGroupView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


@dataclass
class BatchedDeploymentGroupReport:
    """Totals of batched deployment groups by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_deployment_group_report(
    title: str,
    items: list[BatchedDeploymentGroup],
    clock: Clock,
) -> BatchedDeploymentGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedDeploymentGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedDeploymentGroupWorkflow:
    """Moves batched deployment groups through their life cycle and keeps a journal of what it did."""

    store: BatchedDeploymentGroupStore
    validator: BatchedDeploymentGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched deployment group {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedDeploymentGroupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched deployment group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedDeploymentGroupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_batched_deployment_group_workflow(
    store: BatchedDeploymentGroupStore,
    clock: Clock,
) -> BatchedDeploymentGroupWorkflow:
    return BatchedDeploymentGroupWorkflow(
        store=store,
        validator=default_batched_deployment_group_validator(),
        clock=clock,
        journal=[],
    )


def batched_deployment_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_deployment_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-deployment-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
