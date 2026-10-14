"""Tiered retention ledgers: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.manual_audit_manifest.batched_audit_agreement import BatchedAuditAgreement
from acme_data.domains.governance.audit.manual_audit_manifest.tiered_audit_cycle import classify_tiered_audit_cycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredRetentionLedgerStatus(StrEnum):
    """Where a tiered retention ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredRetentionLedger:
    """A tiered retention ledger. Its code is unique within a tenant."""

    code: str
    title: str
    row_count: int
    expires_at: int
    batch_size: int
    weight: float
    archived: bool
    status: TieredRetentionLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRetentionLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredRetentionLedgerStatus) -> bool:
        match self.status:
            case TieredRetentionLedgerStatus.CREATED:
                return next_ == TieredRetentionLedgerStatus.RETIRED
            case TieredRetentionLedgerStatus.VALIDATED:
                match next_:
                    case TieredRetentionLedgerStatus.PUBLISHED | TieredRetentionLedgerStatus.RETIRED:
                        return True
                return False
            case TieredRetentionLedgerStatus.PUBLISHED:
                match next_:
                    case TieredRetentionLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredRetentionLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered retention ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered retention ledger'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) * float(self.expires_at), 2)

    def copy(self) -> TieredRetentionLedger:
        return TieredRetentionLedger(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            expires_at=self.expires_at,
            batch_size=self.batch_size,
            weight=self.weight,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_retention_ledger(code: str, title: str) -> TieredRetentionLedger:
    """Starts a tiered retention ledger in status created."""
    return TieredRetentionLedger(
        code=code,
        title=title,
        row_count=0,
        expires_at=0,
        batch_size=0,
        weight=0.0,
        archived=False,
        status=TieredRetentionLedgerStatus.CREATED,
    )


class TieredRetentionLedgerRule(Protocol):
    """A rule a tiered retention ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredRetentionLedger) -> list[str]: ...


@dataclass
class TieredRetentionLedgerRequiredTitleRule:
    message: str

    def check(self, item: TieredRetentionLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRetentionLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredRetentionLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class TieredRetentionLedgerCodeLengthRule:
    max_length: int

    def check(self, item: TieredRetentionLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRetentionLedgerBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TieredRetentionLedger) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredRetentionLedgerExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredRetentionLedger) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class TieredRetentionLedgerValidator:
    """Runs every rule of a tiered retention ledger."""

    rules: list[TieredRetentionLedgerRule]

    def validate(self, item: TieredRetentionLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredRetentionLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRetentionLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_retention_ledger_validator() -> TieredRetentionLedgerValidator:
    return TieredRetentionLedgerValidator(
        rules=[TieredRetentionLedgerRequiredTitleRule(message="tiered retention ledger needs a value"), TieredRetentionLedgerAllowedCodeRule(allowed=["pending"]), TieredRetentionLedgerCodeLengthRule(max_length=1000), TieredRetentionLedgerBatchSizeRangeRule(min=1000, max=86400), TieredRetentionLedgerExpiresAtRangeRule(min=32, max=86400)],
    )


class TieredRetentionLedgerStore(Protocol):
    """Keeps tiered retention ledgers by code."""

    def find(self, code: str) -> TieredRetentionLedger | None: ...

    def save(self, item: TieredRetentionLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRetentionLedger]: ...


@dataclass
class MemoryTieredRetentionLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRetentionLedger]
    order: list[str]

    def find(self, code: str) -> TieredRetentionLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRetentionLedger) -> None:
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

    def list(self) -> list[TieredRetentionLedger]:
        out: list[TieredRetentionLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_retention_ledger_store() -> TieredRetentionLedgerStore:
    return MemoryTieredRetentionLedgerStore(items={}, order=[])


@dataclass
class CachedTieredRetentionLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRetentionLedgerStore
    entries: dict[str, TieredRetentionLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRetentionLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRetentionLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRetentionLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRetentionLedger]:
        return self.inner.list()


def new_cached_tiered_retention_ledger_store(
    inner: MemoryTieredRetentionLedgerStore,
    ttl: int,
    clock: Clock,
) -> TieredRetentionLedgerStore:
    return CachedTieredRetentionLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRetentionLedgerQuery:
    """Selects tiered retention ledgers. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRetentionLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRetentionLedger]) -> list[TieredRetentionLedger]:
        matched: list[TieredRetentionLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_retention_ledgers(
    store: TieredRetentionLedgerStore,
    query: TieredRetentionLedgerQuery,
) -> list[TieredRetentionLedger]:
    return query.apply(store.list())


@dataclass
class TieredRetentionLedgerReport:
    """Totals of tiered retention ledgers by title."""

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


def build_tiered_retention_ledger_report(
    title: str,
    items: list[TieredRetentionLedger],
    clock: Clock,
) -> TieredRetentionLedgerReport:
    groups: dict[str, list[TieredRetentionLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredRetentionLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return TieredRetentionLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredRetentionLedgerService:
    """Moves tiered retention ledgers through their life cycle and keeps a journal of what it did."""

    store: TieredRetentionLedgerStore
    validator: TieredRetentionLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRetentionLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRetentionLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_retention_ledger_service(
    store: TieredRetentionLedgerStore,
    clock: Clock,
) -> TieredRetentionLedgerService:
    return TieredRetentionLedgerService(
        store=store,
        validator=default_tiered_retention_ledger_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_retention_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_retention_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def tiered_retention_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14427.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14427.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tiered_retention_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-retention-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_audit_agreements_for_ledger(items: list[BatchedAuditAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_tiered_retention_ledgers_from_agreement(
    items: list[BatchedAuditAgreement],
) -> list[TieredRetentionLedger]:
    out: list[TieredRetentionLedger] = []
    for item in items:
        derived = new_tiered_retention_ledger(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def score_tiered_retention_ledger(item: TieredRetentionLedger) -> str:
    return classify_tiered_audit_cycle(item.projected_exposure())
