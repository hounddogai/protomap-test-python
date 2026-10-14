"""Backfill audits: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillAuditStatus(StrEnum):
    """Where a backfill audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BackfillAudit:
    """A backfill audit. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    minimum: float
    version: int
    bytes_scanned: int
    budget: float
    country: str
    status: BackfillAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillAuditStatus) -> bool:
        match self.status:
            case BackfillAuditStatus.REQUESTED:
                return next_ == BackfillAuditStatus.REVOKED
            case BackfillAuditStatus.GRANTED:
                return next_ == BackfillAuditStatus.REVOKED
            case BackfillAuditStatus.REVOKED:
                return next_ == BackfillAuditStatus.EXPIRED
        return False

    def move_to(self, next_: BackfillAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.minimum + float(self.version), 2)

    def copy(self) -> BackfillAudit:
        return BackfillAudit(
            code=self.code,
            name=self.name,
            amount=self.amount,
            minimum=self.minimum,
            version=self.version,
            bytes_scanned=self.bytes_scanned,
            budget=self.budget,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_backfill_audit(code: str, name: str) -> BackfillAudit:
    """Starts a backfill audit in status requested."""
    return BackfillAudit(
        code=code,
        name=name,
        amount=0.0,
        minimum=0.0,
        version=0,
        bytes_scanned=0,
        budget=0.0,
        country="",
        status=BackfillAuditStatus.REQUESTED,
    )


class BackfillAuditRule(Protocol):
    """A rule a backfill audit must pass. Check returns its problems, or none."""

    def check(self, item: BackfillAudit) -> list[str]: ...


@dataclass
class BackfillAuditBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: BackfillAudit) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillAuditRequiredCountryRule:
    message: str

    def check(self, item: BackfillAudit) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillAuditRequiredNameRule:
    message: str

    def check(self, item: BackfillAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillAuditVersionRangeRule:
    min: int
    max: int

    def check(self, item: BackfillAudit) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class BackfillAuditNameLengthRule:
    max_length: int

    def check(self, item: BackfillAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillAuditRequiredCodeRule:
    message: str

    def check(self, item: BackfillAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillAuditValidator:
    """Runs every rule of a backfill audit."""

    rules: list[BackfillAuditRule]

    def validate(self, item: BackfillAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_audit_validator() -> BackfillAuditValidator:
    return BackfillAuditValidator(
        rules=[BackfillAuditBytesScannedRangeRule(min=120, max=1000), BackfillAuditRequiredCountryRule(message="backfill audit needs a value"), BackfillAuditRequiredNameRule(message="backfill audit needs this field"), BackfillAuditVersionRangeRule(min=16, max=64), BackfillAuditNameLengthRule(max_length=1000), BackfillAuditRequiredCodeRule(message="backfill audit needs this field")],
    )


class BackfillAuditStore(Protocol):
    """Keeps backfill audits by code."""

    def find(self, code: str) -> BackfillAudit | None: ...

    def save(self, item: BackfillAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillAudit]: ...


@dataclass
class MemoryBackfillAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillAudit]
    order: list[str]

    def find(self, code: str) -> BackfillAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillAudit) -> None:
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

    def list(self) -> list[BackfillAudit]:
        out: list[BackfillAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_audit_store() -> BackfillAuditStore:
    return MemoryBackfillAuditStore(items={}, order=[])


@dataclass
class CachedBackfillAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillAuditStore
    entries: dict[str, BackfillAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillAudit]:
        return self.inner.list()


def new_cached_backfill_audit_store(inner: MemoryBackfillAuditStore, ttl: int, clock: Clock) -> BackfillAuditStore:
    return CachedBackfillAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillAuditQuery:
    """Selects backfill audits. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillAudit]) -> list[BackfillAudit]:
        matched: list[BackfillAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_audits(store: BackfillAuditStore, query: BackfillAuditQuery) -> list[BackfillAudit]:
    return query.apply(store.list())


@dataclass
class BackfillAuditReport:
    """Totals of backfill audits by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_backfill_audit_report(title: str, items: list[BackfillAudit], clock: Clock) -> BackfillAuditReport:
    groups: dict[str, list[BackfillAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return BackfillAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillAuditManager:
    """Moves backfill audits through their life cycle and keeps a journal of what it did."""

    store: BackfillAuditStore
    validator: BackfillAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillAuditStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillAuditStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_backfill_audit_manager(store: BackfillAuditStore, clock: Clock) -> BackfillAuditManager:
    return BackfillAuditManager(store=store, validator=default_backfill_audit_validator(), clock=clock, journal=[])


def backfill_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87962.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87962.0:
            break
        spent += amount
        accepted += 1
    return accepted


def backfill_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_backfill_audit_code(code: str) -> str:
    """Puts a backfill audit code in its canonical BA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BA-"):
        return clean
    return f"BA-{clean.replace(' ', '-')}"
