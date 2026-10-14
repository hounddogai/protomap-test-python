"""Audit plans: the record, its validation rules, stores, workflow, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.digest.primary_retention_estimate import PrimaryRetentionEstimate
from acme_data.domains.governance.retention.digest.retention_plan import retention_plan_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class AuditPlanStatus(StrEnum):
    """Where a audit plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AuditPlan:
    """A audit plan as the audit team keeps it."""

    code: str
    name: str
    archived: bool
    notes: str
    priority: int
    approved: bool
    drift: float
    tags: list[str]
    capacity: int
    status: AuditPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AuditPlanStatus) -> bool:
        match self.status:
            case AuditPlanStatus.REQUESTED:
                match next_:
                    case AuditPlanStatus.GRANTED:
                        return True
                return False
            case AuditPlanStatus.GRANTED:
                match next_:
                    case AuditPlanStatus.REVOKED | AuditPlanStatus.EXPIRED:
                        return True
                return False
            case AuditPlanStatus.REVOKED:
                return next_ == AuditPlanStatus.EXPIRED
        return False

    def move_to(self, next_: AuditPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.priority) * self.drift, 2)

    def copy(self) -> AuditPlan:
        return AuditPlan(
            code=self.code,
            name=self.name,
            archived=self.archived,
            notes=self.notes,
            priority=self.priority,
            approved=self.approved,
            drift=self.drift,
            tags=self.tags,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_plan(code: str, name: str) -> AuditPlan:
    """Starts a audit plan in status requested."""
    return AuditPlan(
        code=code,
        name=name,
        archived=False,
        notes="",
        priority=0,
        approved=False,
        drift=0.0,
        tags=[],
        capacity=0,
        status=AuditPlanStatus.REQUESTED,
    )


class AuditPlanRule(Protocol):
    """A rule a audit plan must pass. Check returns its problems, or none."""

    def check(self, item: AuditPlan) -> list[str]: ...


@dataclass
class AuditPlanDriftRangeRule:
    min: float
    max: float

    def check(self, item: AuditPlan) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AuditPlanNotesLengthRule:
    max_length: int

    def check(self, item: AuditPlan) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditPlanArchivedGuardRule:
    limit: int

    def check(self, item: AuditPlan) -> list[str]:
        if item.archived and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while archived"]
        return []


@dataclass
class AuditPlanCodePrefixRule:
    prefix: str

    def check(self, item: AuditPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditPlanValidator:
    """Runs every rule of a audit plan."""

    rules: list[AuditPlanRule]

    def validate(self, item: AuditPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_plan_validator() -> AuditPlanValidator:
    return AuditPlanValidator(
        rules=[AuditPlanDriftRangeRule(min=7.6, max=3075.1), AuditPlanNotesLengthRule(max_length=3600), AuditPlanArchivedGuardRule(limit=255), AuditPlanCodePrefixRule(prefix="OPS")],
    )


class AuditPlanStore(Protocol):
    """Keeps audit plans by code."""

    def find(self, code: str) -> AuditPlan | None: ...

    def save(self, item: AuditPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditPlan]: ...


@dataclass
class MemoryAuditPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditPlan]
    order: list[str]

    def find(self, code: str) -> AuditPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditPlan) -> None:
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

    def list(self) -> list[AuditPlan]:
        out: list[AuditPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_plan_store() -> AuditPlanStore:
    return MemoryAuditPlanStore(items={}, order=[])


@dataclass
class CachedAuditPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditPlanStore
    entries: dict[str, AuditPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditPlan]:
        return self.inner.list()


def new_cached_audit_plan_store(inner: MemoryAuditPlanStore, ttl: int, clock: Clock) -> AuditPlanStore:
    return CachedAuditPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditPlanQuery:
    """Selects audit plans. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditPlan]) -> list[AuditPlan]:
        matched: list[AuditPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_plans(store: AuditPlanStore, query: AuditPlanQuery) -> list[AuditPlan]:
    return query.apply(store.list())


@dataclass
class AuditPlanWorkflow:
    """Moves audit plans through their life cycle and keeps a journal of what it did."""

    store: AuditPlanStore
    validator: AuditPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditPlanStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditPlanStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_audit_plan_workflow(store: AuditPlanStore, clock: Clock) -> AuditPlanWorkflow:
    return AuditPlanWorkflow(store=store, validator=default_audit_plan_validator(), clock=clock, journal=[])


def merge_audit_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_audit_plan_code(code: str) -> str:
    """Puts a audit plan code in its canonical AP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AP-"):
        return clean
    return f"AP-{clean.replace(' ', '-')}"


def classify_audit_plan(score: float) -> str:
    """Names the band a audit plan score falls in."""
    if score < 23.1:
        return "high"
    if score < 40.3:
        return "elevated"
    return "medium"


def summarize_primary_retention_estimates_for_plan(items: list[PrimaryRetentionEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_audit_plans_from_estimate(items: list[PrimaryRetentionEstimate]) -> list[AuditPlan]:
    out: list[AuditPlan] = []
    for item in items:
        derived = new_audit_plan(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_audit_plan(item: AuditPlan) -> str:
    return retention_plan_bucket(item.weighted_total())
