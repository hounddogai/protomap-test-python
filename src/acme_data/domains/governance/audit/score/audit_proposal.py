"""Audit proposals: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditProposalStatus(StrEnum):
    """Where a audit proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditProposal:
    """One audit proposal, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    visible: bool
    accuracy: float
    starts_at: int
    sequence: int
    grace_days: int
    amount: float
    status: AuditProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditProposalStatus) -> bool:
        match self.status:
            case AuditProposalStatus.DRAFT:
                match next_:
                    case AuditProposalStatus.CLOSED:
                        return True
                return False
            case AuditProposalStatus.PENDING:
                return next_ == AuditProposalStatus.ACTIVE
            case AuditProposalStatus.ACTIVE:
                return next_ == AuditProposalStatus.CLOSED
            case AuditProposalStatus.SUSPENDED:
                return next_ == AuditProposalStatus.CLOSED
        return False

    def move_to(self, next_: AuditProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(float(self.grace_days) * float(self.window_days), 2)

    def copy(self) -> AuditProposal:
        return AuditProposal(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            visible=self.visible,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            sequence=self.sequence,
            grace_days=self.grace_days,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_proposal(code: str, name: str) -> AuditProposal:
    """Starts a audit proposal in status draft."""
    return AuditProposal(
        code=code,
        name=name,
        window_days=0,
        visible=False,
        accuracy=0.0,
        starts_at=0,
        sequence=0,
        grace_days=0,
        amount=0.0,
        status=AuditProposalStatus.DRAFT,
    )


class AuditProposalRule(Protocol):
    """A rule a audit proposal must pass. Check returns its problems, or none."""

    def check(self, item: AuditProposal) -> list[str]: ...


@dataclass
class AuditProposalVisibleGuardRule:
    limit: int

    def check(self, item: AuditProposal) -> list[str]:
        if item.visible and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while visible"]
        return []


@dataclass
class AuditProposalRequiredCodeRule:
    message: str

    def check(self, item: AuditProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditProposalRequiredNameRule:
    message: str

    def check(self, item: AuditProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditProposalCodeLengthRule:
    max_length: int

    def check(self, item: AuditProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditProposalSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AuditProposal) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditProposalValidator:
    """Runs every rule of a audit proposal."""

    rules: list[AuditProposalRule]

    def validate(self, item: AuditProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_proposal_validator() -> AuditProposalValidator:
    return AuditProposalValidator(
        rules=[AuditProposalVisibleGuardRule(limit=1000), AuditProposalRequiredCodeRule(message="audit proposal needs an entry"), AuditProposalRequiredNameRule(message="audit proposal needs a value"), AuditProposalCodeLengthRule(max_length=120), AuditProposalSequenceRangeRule(min=64, max=80)],
    )


class AuditProposalStore(Protocol):
    """Keeps audit proposals by code."""

    def find(self, code: str) -> AuditProposal | None: ...

    def save(self, item: AuditProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditProposal]: ...


@dataclass
class MemoryAuditProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditProposal]
    order: list[str]

    def find(self, code: str) -> AuditProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditProposal) -> None:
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

    def list(self) -> list[AuditProposal]:
        out: list[AuditProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_proposal_store() -> AuditProposalStore:
    return MemoryAuditProposalStore(items={}, order=[])


@dataclass
class CachedAuditProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditProposalStore
    entries: dict[str, AuditProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditProposal]:
        return self.inner.list()


def new_cached_audit_proposal_store(inner: MemoryAuditProposalStore, ttl: int, clock: Clock) -> AuditProposalStore:
    return CachedAuditProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditProposalQuery:
    """Selects audit proposals. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditProposal]) -> list[AuditProposal]:
        matched: list[AuditProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_proposals(store: AuditProposalStore, query: AuditProposalQuery) -> list[AuditProposal]:
    return query.apply(store.list())


@dataclass
class AuditProposalReport:
    """Totals of audit proposals by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_audit_proposal_report(title: str, items: list[AuditProposal], clock: Clock) -> AuditProposalReport:
    groups: dict[str, list[AuditProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return AuditProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AuditProposalWorkflow:
    """Moves audit proposals through their life cycle and keeps a journal of what it did."""

    store: AuditProposalStore
    validator: AuditProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditProposalStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditProposalStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_audit_proposal_workflow(store: AuditProposalStore, clock: Clock) -> AuditProposalWorkflow:
    return AuditProposalWorkflow(store=store, validator=default_audit_proposal_validator(), clock=clock, journal=[])


def normalize_audit_proposal_code(code: str) -> str:
    """Puts a audit proposal code in its canonical AP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AP-"):
        return clean
    return f"AP-{clean.replace(' ', '-')}"


def probe_audit_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
