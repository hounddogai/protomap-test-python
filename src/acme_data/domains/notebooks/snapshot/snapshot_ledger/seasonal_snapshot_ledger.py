"""Seasonal snapshot ledgers: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalSnapshotLedgerStatus(StrEnum):
    """Where a seasonal snapshot ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalSnapshotLedger:
    """A seasonal snapshot ledger. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    ratio: float
    null_ratio: float
    priority: int
    status: SeasonalSnapshotLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSnapshotLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalSnapshotLedgerStatus) -> bool:
        match self.status:
            case SeasonalSnapshotLedgerStatus.PROPOSED:
                return next_ == SeasonalSnapshotLedgerStatus.APPROVED
            case SeasonalSnapshotLedgerStatus.APPROVED:
                match next_:
                    case SeasonalSnapshotLedgerStatus.REJECTED | SeasonalSnapshotLedgerStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalSnapshotLedgerStatus.REJECTED:
                return next_ == SeasonalSnapshotLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalSnapshotLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal snapshot ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(self.ratio - self.null_ratio, 2)

    def copy(self) -> SeasonalSnapshotLedger:
        return SeasonalSnapshotLedger(
            code=self.code,
            name=self.name,
            approved=self.approved,
            ratio=self.ratio,
            null_ratio=self.null_ratio,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_snapshot_ledger(code: str, name: str) -> SeasonalSnapshotLedger:
    """Starts a seasonal snapshot ledger in status proposed."""
    return SeasonalSnapshotLedger(
        code=code,
        name=name,
        approved=False,
        ratio=0.0,
        null_ratio=0.0,
        priority=0,
        status=SeasonalSnapshotLedgerStatus.PROPOSED,
    )


class SeasonalSnapshotLedgerRule(Protocol):
    """A rule a seasonal snapshot ledger must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSnapshotLedger) -> list[str]: ...


@dataclass
class SeasonalSnapshotLedgerCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalSnapshotLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalSnapshotLedgerNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalSnapshotLedger) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalSnapshotLedgerRequiredCodeRule:
    message: str

    def check(self, item: SeasonalSnapshotLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotLedgerValidator:
    """Runs every rule of a seasonal snapshot ledger."""

    rules: list[SeasonalSnapshotLedgerRule]

    def validate(self, item: SeasonalSnapshotLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalSnapshotLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSnapshotLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_snapshot_ledger_validator() -> SeasonalSnapshotLedgerValidator:
    return SeasonalSnapshotLedgerValidator(
        rules=[SeasonalSnapshotLedgerCodePrefixRule(prefix="OPS"), SeasonalSnapshotLedgerNullRatioRangeRule(min=4.7, max=3524.2), SeasonalSnapshotLedgerRequiredCodeRule(message="seasonal snapshot ledger needs an entry")],
    )


class SeasonalSnapshotLedgerStore(Protocol):
    """Keeps seasonal snapshot ledgers by code."""

    def find(self, code: str) -> SeasonalSnapshotLedger | None: ...

    def save(self, item: SeasonalSnapshotLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSnapshotLedger]: ...


@dataclass
class MemorySeasonalSnapshotLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSnapshotLedger]
    order: list[str]

    def find(self, code: str) -> SeasonalSnapshotLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSnapshotLedger) -> None:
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

    def list(self) -> list[SeasonalSnapshotLedger]:
        out: list[SeasonalSnapshotLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_snapshot_ledger_store() -> SeasonalSnapshotLedgerStore:
    return MemorySeasonalSnapshotLedgerStore(items={}, order=[])


@dataclass
class CachedSeasonalSnapshotLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSnapshotLedgerStore
    entries: dict[str, SeasonalSnapshotLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSnapshotLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSnapshotLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSnapshotLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSnapshotLedger]:
        return self.inner.list()


def new_cached_seasonal_snapshot_ledger_store(
    inner: MemorySeasonalSnapshotLedgerStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSnapshotLedgerStore:
    return CachedSeasonalSnapshotLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSnapshotLedgerQuery:
    """Selects seasonal snapshot ledgers. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSnapshotLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSnapshotLedger]) -> list[SeasonalSnapshotLedger]:
        matched: list[SeasonalSnapshotLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_snapshot_ledgers(
    store: SeasonalSnapshotLedgerStore,
    query: SeasonalSnapshotLedgerQuery,
) -> list[SeasonalSnapshotLedger]:
    return query.apply(store.list())


@dataclass
class SeasonalSnapshotLedgerReport:
    """Totals of seasonal snapshot ledgers by name."""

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


def build_seasonal_snapshot_ledger_report(
    title: str,
    items: list[SeasonalSnapshotLedger],
    clock: Clock,
) -> SeasonalSnapshotLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalSnapshotLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalSnapshotLedgerWorkflow:
    """Moves seasonal snapshot ledgers through their life cycle and keeps a journal of what it did."""

    store: SeasonalSnapshotLedgerStore
    validator: SeasonalSnapshotLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal snapshot ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalSnapshotLedgerStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal snapshot ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalSnapshotLedgerStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_seasonal_snapshot_ledger_workflow(
    store: SeasonalSnapshotLedgerStore,
    clock: Clock,
) -> SeasonalSnapshotLedgerWorkflow:
    return SeasonalSnapshotLedgerWorkflow(
        store=store,
        validator=default_seasonal_snapshot_ledger_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_snapshot_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_seasonal_snapshot_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-snapshot-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
