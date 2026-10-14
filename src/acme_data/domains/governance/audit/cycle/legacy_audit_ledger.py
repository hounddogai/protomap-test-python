"""Legacy audit ledgers: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.forecast.purpose_forecast import (
    PurposeForecast,
    classify_purpose_forecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyAuditLedgerStatus(StrEnum):
    """Where a legacy audit ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyAuditLedger:
    """One legacy audit ledger, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    owner_team: str
    null_ratio: float
    unit: str
    retries: int
    category: str
    locale: str
    duration_minutes: int
    status: LegacyAuditLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAuditLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyAuditLedgerStatus) -> bool:
        match self.status:
            case LegacyAuditLedgerStatus.DRAFT:
                return next_ == LegacyAuditLedgerStatus.SUSPENDED or next_ == LegacyAuditLedgerStatus.CLOSED
            case LegacyAuditLedgerStatus.PENDING:
                match next_:
                    case LegacyAuditLedgerStatus.SUSPENDED | LegacyAuditLedgerStatus.CLOSED:
                        return True
                return False
            case LegacyAuditLedgerStatus.ACTIVE:
                match next_:
                    case LegacyAuditLedgerStatus.SUSPENDED | LegacyAuditLedgerStatus.CLOSED:
                        return True
                return False
            case LegacyAuditLedgerStatus.SUSPENDED:
                match next_:
                    case LegacyAuditLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAuditLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy audit ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.duration_minutes) - self.drift, 2)

    def copy(self) -> LegacyAuditLedger:
        return LegacyAuditLedger(
            code=self.code,
            title=self.title,
            drift=self.drift,
            owner_team=self.owner_team,
            null_ratio=self.null_ratio,
            unit=self.unit,
            retries=self.retries,
            category=self.category,
            locale=self.locale,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_audit_ledger(code: str, title: str) -> LegacyAuditLedger:
    """Starts a legacy audit ledger in status draft."""
    return LegacyAuditLedger(
        code=code,
        title=title,
        drift=0.0,
        owner_team="",
        null_ratio=0.0,
        unit="",
        retries=0,
        category="",
        locale="",
        duration_minutes=0,
        status=LegacyAuditLedgerStatus.DRAFT,
    )


class LegacyAuditLedgerRule(Protocol):
    """A rule a legacy audit ledger must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAuditLedger) -> list[str]: ...


@dataclass
class LegacyAuditLedgerRequiredTitleRule:
    message: str

    def check(self, item: LegacyAuditLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAuditLedgerUnitLengthRule:
    max_length: int

    def check(self, item: LegacyAuditLedger) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAuditLedgerDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyAuditLedger) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LegacyAuditLedgerValidator:
    """Runs every rule of a legacy audit ledger."""

    rules: list[LegacyAuditLedgerRule]

    def validate(self, item: LegacyAuditLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyAuditLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAuditLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_audit_ledger_validator() -> LegacyAuditLedgerValidator:
    return LegacyAuditLedgerValidator(
        rules=[LegacyAuditLedgerRequiredTitleRule(message="legacy audit ledger needs a value"), LegacyAuditLedgerUnitLengthRule(max_length=1000), LegacyAuditLedgerDriftRangeRule(min=7.8, max=3309.9)],
    )


class LegacyAuditLedgerStore(Protocol):
    """Keeps legacy audit ledgers by code."""

    def find(self, code: str) -> LegacyAuditLedger | None: ...

    def save(self, item: LegacyAuditLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyAuditLedger]: ...


@dataclass
class MemoryLegacyAuditLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyAuditLedger]
    order: list[str]

    def find(self, code: str) -> LegacyAuditLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyAuditLedger) -> None:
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

    def list(self) -> list[LegacyAuditLedger]:
        out: list[LegacyAuditLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_audit_ledger_store() -> LegacyAuditLedgerStore:
    return MemoryLegacyAuditLedgerStore(items={}, order=[])


@dataclass
class CachedLegacyAuditLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyAuditLedgerStore
    entries: dict[str, LegacyAuditLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyAuditLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyAuditLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyAuditLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyAuditLedger]:
        return self.inner.list()


def new_cached_legacy_audit_ledger_store(
    inner: MemoryLegacyAuditLedgerStore,
    ttl: int,
    clock: Clock,
) -> LegacyAuditLedgerStore:
    return CachedLegacyAuditLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyAuditLedgerQuery:
    """Selects legacy audit ledgers. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyAuditLedger) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyAuditLedger]) -> list[LegacyAuditLedger]:
        matched: list[LegacyAuditLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_audit_ledgers(
    store: LegacyAuditLedgerStore,
    query: LegacyAuditLedgerQuery,
) -> list[LegacyAuditLedger]:
    return query.apply(store.list())


@dataclass
class LegacyAuditLedgerReport:
    """Totals of legacy audit ledgers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_legacy_audit_ledger_report(
    title: str,
    items: list[LegacyAuditLedger],
    clock: Clock,
) -> LegacyAuditLedgerReport:
    groups: dict[str, list[LegacyAuditLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyAuditLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return LegacyAuditLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyAuditLedgerDesk:
    """Moves legacy audit ledgers through their life cycle and keeps a journal of what it did."""

    store: LegacyAuditLedgerStore
    validator: LegacyAuditLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy audit ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyAuditLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy audit ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyAuditLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_legacy_audit_ledger_desk(store: LegacyAuditLedgerStore, clock: Clock) -> LegacyAuditLedgerDesk:
    return LegacyAuditLedgerDesk(
        store=store,
        validator=default_legacy_audit_ledger_validator(),
        clock=clock,
        journal=[],
    )


def legacy_audit_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_audit_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def legacy_audit_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_legacy_audit_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_purpose_forecasts_for_ledger(items: list[PurposeForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_legacy_audit_ledgers_from_forecast(items: list[PurposeForecast]) -> list[LegacyAuditLedger]:
    out: list[LegacyAuditLedger] = []
    for item in items:
        derived = new_legacy_audit_ledger(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_legacy_audit_ledger(item: LegacyAuditLedger) -> str:
    return classify_purpose_forecast(item.adjusted_volume())
