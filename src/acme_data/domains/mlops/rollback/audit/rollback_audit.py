"""Rollback audits: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.budget.fallback_training_run_tier import (
    normalize_fallback_training_run_tier_code,
)
from acme_data.domains.mlops.training_run.budget.training_run_profile import TrainingRunProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackAuditStatus(StrEnum):
    """Where a rollback audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollbackAudit:
    """A rollback audit. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    batch_size: int
    region: str
    archived: bool
    sequence: int
    schema_version: int
    revision: int
    reviewer: str
    quantity: int
    status: RollbackAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollbackAuditStatus) -> bool:
        match self.status:
            case RollbackAuditStatus.IDLE:
                return next_ == RollbackAuditStatus.DRAINING or next_ == RollbackAuditStatus.STOPPED
            case RollbackAuditStatus.WARMING:
                return next_ == RollbackAuditStatus.DRAINING or next_ == RollbackAuditStatus.STOPPED
            case RollbackAuditStatus.READY:
                return next_ == RollbackAuditStatus.DRAINING
            case RollbackAuditStatus.DRAINING:
                match next_:
                    case RollbackAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(float(self.quantity) - float(self.revision), 2)

    def copy(self) -> RollbackAudit:
        return RollbackAudit(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            batch_size=self.batch_size,
            region=self.region,
            archived=self.archived,
            sequence=self.sequence,
            schema_version=self.schema_version,
            revision=self.revision,
            reviewer=self.reviewer,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rollback_audit(code: str, name: str) -> RollbackAudit:
    """Starts a rollback audit in status idle."""
    return RollbackAudit(
        code=code,
        name=name,
        grace_days=0,
        batch_size=0,
        region="",
        archived=False,
        sequence=0,
        schema_version=0,
        revision=0,
        reviewer="",
        quantity=0,
        status=RollbackAuditStatus.IDLE,
    )


class RollbackAuditRule(Protocol):
    """A rule a rollback audit must pass. Check returns its problems, or none."""

    def check(self, item: RollbackAudit) -> list[str]: ...


@dataclass
class RollbackAuditArchivedGuardRule:
    limit: int

    def check(self, item: RollbackAudit) -> list[str]:
        if item.archived and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while archived"]
        return []


@dataclass
class RollbackAuditCodeLengthRule:
    max_length: int

    def check(self, item: RollbackAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackAuditBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RollbackAudit) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackAuditValidator:
    """Runs every rule of a rollback audit."""

    rules: list[RollbackAuditRule]

    def validate(self, item: RollbackAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_audit_validator() -> RollbackAuditValidator:
    return RollbackAuditValidator(
        rules=[RollbackAuditArchivedGuardRule(limit=86400), RollbackAuditCodeLengthRule(max_length=16), RollbackAuditBatchSizeRangeRule(min=80, max=120)],
    )


class RollbackAuditStore(Protocol):
    """Keeps rollback audits by code."""

    def find(self, code: str) -> RollbackAudit | None: ...

    def save(self, item: RollbackAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackAudit]: ...


@dataclass
class MemoryRollbackAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackAudit]
    order: list[str]

    def find(self, code: str) -> RollbackAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackAudit) -> None:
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

    def list(self) -> list[RollbackAudit]:
        out: list[RollbackAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_audit_store() -> RollbackAuditStore:
    return MemoryRollbackAuditStore(items={}, order=[])


@dataclass
class CachedRollbackAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackAuditStore
    entries: dict[str, RollbackAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackAudit]:
        return self.inner.list()


def new_cached_rollback_audit_store(inner: MemoryRollbackAuditStore, ttl: int, clock: Clock) -> RollbackAuditStore:
    return CachedRollbackAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackAuditQuery:
    """Selects rollback audits. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackAudit) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackAudit]) -> list[RollbackAudit]:
        matched: list[RollbackAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_audits(store: RollbackAuditStore, query: RollbackAuditQuery) -> list[RollbackAudit]:
    return query.apply(store.list())


@dataclass
class RollbackAuditView:
    """How screens and exports show a rollback audit."""

    code: str
    name_text: str
    grace_days: str
    batch_size: str
    region: str
    archived: str
    sequence: str
    schema_version_text: str
    revision_text: str
    reviewer: str
    quantity_text: str
    status_label: str


def to_rollback_audit_view(item: RollbackAudit) -> RollbackAuditView:
    return RollbackAuditView(
        code=item.code,
        name_text=item.name,
        grace_days=str(item.grace_days),
        batch_size=str(item.batch_size),
        region=truncate(item.region, 120),
        archived=f"{item.archived}",
        sequence=str(item.sequence),
        schema_version_text=str(item.schema_version),
        revision_text=str(item.revision),
        reviewer=item.reviewer,
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_audit_views(items: list[RollbackAudit]) -> list[RollbackAuditView]:
    views: list[RollbackAuditView] = []
    for item in items:
        views.append(to_rollback_audit_view(item))
    return views


def sum_rollback_audit_view(view: RollbackAuditView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_batch_size = int(view.batch_size)
    parsed_sequence = int(view.sequence)
    return float(parsed_grace_days) + float(parsed_batch_size) + float(parsed_sequence)


@dataclass
class RollbackAuditReport:
    """Totals of rollback audits by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rollback_audit_report(title: str, items: list[RollbackAudit], clock: Clock) -> RollbackAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return RollbackAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackAuditWorkflow:
    """Moves rollback audits through their life cycle and keeps a journal of what it did."""

    store: RollbackAuditStore
    validator: RollbackAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackAuditStatus.STOPPED)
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


def new_rollback_audit_workflow(store: RollbackAuditStore, clock: Clock) -> RollbackAuditWorkflow:
    return RollbackAuditWorkflow(store=store, validator=default_rollback_audit_validator(), clock=clock, journal=[])


def normalize_rollback_audit_code(code: str) -> str:
    """Puts a rollback audit code in its canonical RA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RA-"):
        return clean
    return f"RA-{clean.replace(' ', '-')}"


def rollback_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90323.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90323.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_training_run_profiles_for_audit(items: list[TrainingRunProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_rollback_audits_from_profile(items: list[TrainingRunProfile]) -> list[RollbackAudit]:
    out: list[RollbackAudit] = []
    for item in items:
        derived = new_rollback_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_rollback_audit(item: RollbackAudit) -> str:
    return normalize_fallback_training_run_tier_code(item.code)
