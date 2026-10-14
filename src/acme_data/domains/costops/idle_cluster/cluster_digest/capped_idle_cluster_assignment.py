"""Capped idle cluster assignments: the record, its validation rules, stores, reports, workflow, and policies."""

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


class CappedIdleClusterAssignmentStatus(StrEnum):
    """Where a capped idle cluster assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedIdleClusterAssignment:
    """The record of a capped idle cluster assignment and its current status."""

    code: str
    label: str
    schema_version: int
    currency: str
    feature_name: str
    status: CappedIdleClusterAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIdleClusterAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedIdleClusterAssignmentStatus) -> bool:
        match self.status:
            case CappedIdleClusterAssignmentStatus.IDLE:
                return next_ == CappedIdleClusterAssignmentStatus.STOPPED
            case CappedIdleClusterAssignmentStatus.WARMING:
                return next_ == CappedIdleClusterAssignmentStatus.READY
            case CappedIdleClusterAssignmentStatus.READY:
                return next_ == CappedIdleClusterAssignmentStatus.DRAINING
            case CappedIdleClusterAssignmentStatus.DRAINING:
                match next_:
                    case CappedIdleClusterAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedIdleClusterAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped idle cluster assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> CappedIdleClusterAssignment:
        return CappedIdleClusterAssignment(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            currency=self.currency,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_idle_cluster_assignment(code: str, label: str) -> CappedIdleClusterAssignment:
    """Starts a capped idle cluster assignment in status idle."""
    return CappedIdleClusterAssignment(
        code=code,
        label=label,
        schema_version=0,
        currency="",
        feature_name="",
        status=CappedIdleClusterAssignmentStatus.IDLE,
    )


class CappedIdleClusterAssignmentRule(Protocol):
    """A rule a capped idle cluster assignment must pass. Check returns its problems, or none."""

    def check(self, item: CappedIdleClusterAssignment) -> list[str]: ...


@dataclass
class CappedIdleClusterAssignmentAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: CappedIdleClusterAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is expired"]
        return []


@dataclass
class CappedIdleClusterAssignmentSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedIdleClusterAssignment) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CappedIdleClusterAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: CappedIdleClusterAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIdleClusterAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: CappedIdleClusterAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIdleClusterAssignmentFeatureNameLengthRule:
    max_length: int

    def check(self, item: CappedIdleClusterAssignment) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIdleClusterAssignmentValidator:
    """Runs every rule of a capped idle cluster assignment."""

    rules: list[CappedIdleClusterAssignmentRule]

    def validate(self, item: CappedIdleClusterAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedIdleClusterAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIdleClusterAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_idle_cluster_assignment_validator() -> CappedIdleClusterAssignmentValidator:
    return CappedIdleClusterAssignmentValidator(
        rules=[CappedIdleClusterAssignmentAllowedFeatureNameRule(allowed=["regional"]), CappedIdleClusterAssignmentSchemaVersionRangeRule(min=64, max=255), CappedIdleClusterAssignmentCodeLengthRule(max_length=86400), CappedIdleClusterAssignmentLabelLengthRule(max_length=1000), CappedIdleClusterAssignmentFeatureNameLengthRule(max_length=80)],
    )


class CappedIdleClusterAssignmentStore(Protocol):
    """Keeps capped idle cluster assignments by code."""

    def find(self, code: str) -> CappedIdleClusterAssignment | None: ...

    def save(self, item: CappedIdleClusterAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIdleClusterAssignment]: ...


@dataclass
class MemoryCappedIdleClusterAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIdleClusterAssignment]
    order: list[str]

    def find(self, code: str) -> CappedIdleClusterAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIdleClusterAssignment) -> None:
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

    def list(self) -> list[CappedIdleClusterAssignment]:
        out: list[CappedIdleClusterAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_idle_cluster_assignment_store() -> CappedIdleClusterAssignmentStore:
    return MemoryCappedIdleClusterAssignmentStore(items={}, order=[])


@dataclass
class CachedCappedIdleClusterAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIdleClusterAssignmentStore
    entries: dict[str, CappedIdleClusterAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIdleClusterAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIdleClusterAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIdleClusterAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIdleClusterAssignment]:
        return self.inner.list()


def new_cached_capped_idle_cluster_assignment_store(
    inner: MemoryCappedIdleClusterAssignmentStore,
    ttl: int,
    clock: Clock,
) -> CappedIdleClusterAssignmentStore:
    return CachedCappedIdleClusterAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIdleClusterAssignmentQuery:
    """Selects capped idle cluster assignments. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIdleClusterAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIdleClusterAssignment]) -> list[CappedIdleClusterAssignment]:
        matched: list[CappedIdleClusterAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_idle_cluster_assignments(
    store: CappedIdleClusterAssignmentStore,
    query: CappedIdleClusterAssignmentQuery,
) -> list[CappedIdleClusterAssignment]:
    return query.apply(store.list())


@dataclass
class CappedIdleClusterAssignmentReport:
    """Totals of capped idle cluster assignments by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_capped_idle_cluster_assignment_report(
    title: str,
    items: list[CappedIdleClusterAssignment],
    clock: Clock,
) -> CappedIdleClusterAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedIdleClusterAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedIdleClusterAssignmentWorkflow:
    """Moves capped idle cluster assignments through their life cycle and keeps a journal of what it did."""

    store: CappedIdleClusterAssignmentStore
    validator: CappedIdleClusterAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped idle cluster assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedIdleClusterAssignmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped idle cluster assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedIdleClusterAssignmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_capped_idle_cluster_assignment_workflow(
    store: CappedIdleClusterAssignmentStore,
    clock: Clock,
) -> CappedIdleClusterAssignmentWorkflow:
    return CappedIdleClusterAssignmentWorkflow(
        store=store,
        validator=default_capped_idle_cluster_assignment_validator(),
        clock=clock,
        journal=[],
    )


def capped_idle_cluster_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76748.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76748.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_idle_cluster_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_idle_cluster_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-idle-cluster-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
