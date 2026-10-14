"""Global training run audits: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalTrainingRunAuditStatus(StrEnum):
    """Where a global training run audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalTrainingRunAudit:
    """The record of a global training run audit and its current status."""

    code: str
    label: str
    schema_version: int
    active: bool
    ceiling: float
    timezone: str
    currency: str
    budget: float
    minimum: float
    approved: bool
    created_at: int
    status: GlobalTrainingRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTrainingRunAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalTrainingRunAuditStatus) -> bool:
        match self.status:
            case GlobalTrainingRunAuditStatus.NEW:
                match next_:
                    case GlobalTrainingRunAuditStatus.RUNNING | GlobalTrainingRunAuditStatus.FAILED:
                        return True
                return False
            case GlobalTrainingRunAuditStatus.QUEUED:
                return next_ == GlobalTrainingRunAuditStatus.DONE
            case GlobalTrainingRunAuditStatus.RUNNING:
                match next_:
                    case GlobalTrainingRunAuditStatus.DONE:
                        return True
                return False
            case GlobalTrainingRunAuditStatus.DONE:
                match next_:
                    case GlobalTrainingRunAuditStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTrainingRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global training run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'global training run audit'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.minimum - self.budget, 2)

    def copy(self) -> GlobalTrainingRunAudit:
        return GlobalTrainingRunAudit(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            active=self.active,
            ceiling=self.ceiling,
            timezone=self.timezone,
            currency=self.currency,
            budget=self.budget,
            minimum=self.minimum,
            approved=self.approved,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_training_run_audit(code: str, label: str) -> GlobalTrainingRunAudit:
    """Starts a global training run audit in status new."""
    return GlobalTrainingRunAudit(
        code=code,
        label=label,
        schema_version=0,
        active=False,
        ceiling=0.0,
        timezone="",
        currency="",
        budget=0.0,
        minimum=0.0,
        approved=False,
        created_at=0,
        status=GlobalTrainingRunAuditStatus.NEW,
    )


class GlobalTrainingRunAuditRule(Protocol):
    """A rule a global training run audit must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTrainingRunAudit) -> list[str]: ...


@dataclass
class GlobalTrainingRunAuditAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: GlobalTrainingRunAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is missing"]
        return []


@dataclass
class GlobalTrainingRunAuditTimezoneLengthRule:
    max_length: int

    def check(self, item: GlobalTrainingRunAudit) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTrainingRunAuditCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTrainingRunAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTrainingRunAuditCurrencyLengthRule:
    max_length: int

    def check(self, item: GlobalTrainingRunAudit) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTrainingRunAuditRequiredTimezoneRule:
    message: str

    def check(self, item: GlobalTrainingRunAudit) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTrainingRunAuditValidator:
    """Runs every rule of a global training run audit."""

    rules: list[GlobalTrainingRunAuditRule]

    def validate(self, item: GlobalTrainingRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTrainingRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTrainingRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_training_run_audit_validator() -> GlobalTrainingRunAuditValidator:
    return GlobalTrainingRunAuditValidator(
        rules=[GlobalTrainingRunAuditAllowedTimezoneRule(allowed=[]), GlobalTrainingRunAuditTimezoneLengthRule(max_length=80), GlobalTrainingRunAuditCodePrefixRule(prefix="Q"), GlobalTrainingRunAuditCurrencyLengthRule(max_length=3600), GlobalTrainingRunAuditRequiredTimezoneRule(message="global training run audit needs a value")],
    )


class GlobalTrainingRunAuditStore(Protocol):
    """Keeps global training run audits by code."""

    def find(self, code: str) -> GlobalTrainingRunAudit | None: ...

    def save(self, item: GlobalTrainingRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTrainingRunAudit]: ...


@dataclass
class MemoryGlobalTrainingRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTrainingRunAudit]
    order: list[str]

    def find(self, code: str) -> GlobalTrainingRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTrainingRunAudit) -> None:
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

    def list(self) -> list[GlobalTrainingRunAudit]:
        out: list[GlobalTrainingRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_training_run_audit_store() -> GlobalTrainingRunAuditStore:
    return MemoryGlobalTrainingRunAuditStore(items={}, order=[])


@dataclass
class CachedGlobalTrainingRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTrainingRunAuditStore
    entries: dict[str, GlobalTrainingRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTrainingRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTrainingRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTrainingRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTrainingRunAudit]:
        return self.inner.list()


def new_cached_global_training_run_audit_store(
    inner: MemoryGlobalTrainingRunAuditStore,
    ttl: int,
    clock: Clock,
) -> GlobalTrainingRunAuditStore:
    return CachedGlobalTrainingRunAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTrainingRunAuditQuery:
    """Selects global training run audits. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTrainingRunAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTrainingRunAudit]) -> list[GlobalTrainingRunAudit]:
        matched: list[GlobalTrainingRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_training_run_audits(
    store: GlobalTrainingRunAuditStore,
    query: GlobalTrainingRunAuditQuery,
) -> list[GlobalTrainingRunAudit]:
    return query.apply(store.list())


@dataclass
class GlobalTrainingRunAuditView:
    """How screens and exports show a global training run audit."""

    code: str
    label_text: str
    schema_version: str
    active_text: str
    ceiling: str
    timezone: str
    currency: str
    budget: str
    minimum: str
    approved: str
    created_at_text: str
    status_label: str


def to_global_training_run_audit_view(item: GlobalTrainingRunAudit) -> GlobalTrainingRunAuditView:
    return GlobalTrainingRunAuditView(
        code=item.code,
        label_text=truncate(item.label, 64),
        schema_version=str(item.schema_version),
        active_text=f"{item.active}",
        ceiling=format(item.ceiling, ".2f"),
        timezone=item.timezone,
        currency=item.currency,
        budget=format(item.budget, ".2f"),
        minimum=format(item.minimum, ".2f"),
        approved=f"{item.approved}",
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_training_run_audit_views(items: list[GlobalTrainingRunAudit]) -> list[GlobalTrainingRunAuditView]:
    views: list[GlobalTrainingRunAuditView] = []
    for item in items:
        views.append(to_global_training_run_audit_view(item))
    return views


def sum_global_training_run_audit_view(view: GlobalTrainingRunAuditView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_ceiling = float(view.ceiling)
    parsed_budget = float(view.budget)
    return float(parsed_schema_version) + parsed_ceiling + parsed_budget


@dataclass
class GlobalTrainingRunAuditWorkflow:
    """Moves global training run audits through their life cycle and keeps a journal of what it did."""

    store: GlobalTrainingRunAuditStore
    validator: GlobalTrainingRunAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global training run audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTrainingRunAuditStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global training run audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTrainingRunAuditStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_training_run_audit_workflow(
    store: GlobalTrainingRunAuditStore,
    clock: Clock,
) -> GlobalTrainingRunAuditWorkflow:
    return GlobalTrainingRunAuditWorkflow(
        store=store,
        validator=default_global_training_run_audit_validator(),
        clock=clock,
        journal=[],
    )


def probe_global_training_run_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-training-run-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_training_run_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_training_run_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
