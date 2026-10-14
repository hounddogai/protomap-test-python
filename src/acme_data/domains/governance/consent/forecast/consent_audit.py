"""Consent audits: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentAuditStatus(StrEnum):
    """Where a consent audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentAudit:
    """A consent audit. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    label: str
    window_days: int
    cost: float
    priority: int
    floor_value: float
    row_count: int
    status: ConsentAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentAuditStatus) -> bool:
        match self.status:
            case ConsentAuditStatus.DRAFT:
                match next_:
                    case ConsentAuditStatus.PENDING:
                        return True
                return False
            case ConsentAuditStatus.PENDING:
                return next_ == ConsentAuditStatus.ACTIVE
            case ConsentAuditStatus.ACTIVE:
                match next_:
                    case ConsentAuditStatus.CLOSED:
                        return True
                return False
            case ConsentAuditStatus.SUSPENDED:
                return next_ == ConsentAuditStatus.CLOSED
        return False

    def move_to(self, next_: ConsentAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consent audit'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.priority) - float(self.batch_size), 2)

    def copy(self) -> ConsentAudit:
        return ConsentAudit(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            label=self.label,
            window_days=self.window_days,
            cost=self.cost,
            priority=self.priority,
            floor_value=self.floor_value,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consent_audit(code: str, name: str) -> ConsentAudit:
    """Starts a consent audit in status draft."""
    return ConsentAudit(
        code=code,
        name=name,
        batch_size=0,
        label="",
        window_days=0,
        cost=0.0,
        priority=0,
        floor_value=0.0,
        row_count=0,
        status=ConsentAuditStatus.DRAFT,
    )


class ConsentAuditRule(Protocol):
    """A rule a consent audit must pass. Check returns its problems, or none."""

    def check(self, item: ConsentAudit) -> list[str]: ...


@dataclass
class ConsentAuditRequiredCodeRule:
    message: str

    def check(self, item: ConsentAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentAuditCodePrefixRule:
    prefix: str

    def check(self, item: ConsentAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentAuditLabelLengthRule:
    max_length: int

    def check(self, item: ConsentAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentAuditRequiredNameRule:
    message: str

    def check(self, item: ConsentAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsentAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class ConsentAuditNameLengthRule:
    max_length: int

    def check(self, item: ConsentAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentAuditValidator:
    """Runs every rule of a consent audit."""

    rules: list[ConsentAuditRule]

    def validate(self, item: ConsentAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_audit_validator() -> ConsentAuditValidator:
    return ConsentAuditValidator(
        rules=[ConsentAuditRequiredCodeRule(message="consent audit needs a value"), ConsentAuditCodePrefixRule(prefix="X"), ConsentAuditLabelLengthRule(max_length=32), ConsentAuditRequiredNameRule(message="consent audit needs a value"), ConsentAuditAllowedCodeRule(allowed=[]), ConsentAuditNameLengthRule(max_length=120)],
    )


class ConsentAuditStore(Protocol):
    """Keeps consent audits by code."""

    def find(self, code: str) -> ConsentAudit | None: ...

    def save(self, item: ConsentAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentAudit]: ...


@dataclass
class MemoryConsentAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentAudit]
    order: list[str]

    def find(self, code: str) -> ConsentAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentAudit) -> None:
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

    def list(self) -> list[ConsentAudit]:
        out: list[ConsentAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_audit_store() -> ConsentAuditStore:
    return MemoryConsentAuditStore(items={}, order=[])


@dataclass
class CachedConsentAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentAuditStore
    entries: dict[str, ConsentAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentAudit]:
        return self.inner.list()


def new_cached_consent_audit_store(inner: MemoryConsentAuditStore, ttl: int, clock: Clock) -> ConsentAuditStore:
    return CachedConsentAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentAuditQuery:
    """Selects consent audits. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentAudit]) -> list[ConsentAudit]:
        matched: list[ConsentAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_audits(store: ConsentAuditStore, query: ConsentAuditQuery) -> list[ConsentAudit]:
    return query.apply(store.list())


@dataclass
class ConsentAuditReport:
    """Totals of consent audits by name."""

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


def build_consent_audit_report(title: str, items: list[ConsentAudit], clock: Clock) -> ConsentAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ConsentAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentAuditService:
    """Moves consent audits through their life cycle and keeps a journal of what it did."""

    store: ConsentAuditStore
    validator: ConsentAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_consent_audit_service(store: ConsentAuditStore, clock: Clock) -> ConsentAuditService:
    return ConsentAuditService(store=store, validator=default_consent_audit_validator(), clock=clock, journal=[])


def consent_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69832.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69832.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_consent_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def consent_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def consent_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
