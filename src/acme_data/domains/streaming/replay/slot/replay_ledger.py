"""Replay ledgers: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayLedgerStatus(StrEnum):
    """Where a replay ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ReplayLedger:
    """One replay ledger, with what the planners need to act on it."""

    code: str
    name: str
    contact_email: str
    column: str
    partition: str
    grace_days: int
    feature_name: str
    margin: float
    approved: bool
    timezone: str
    accuracy: float
    status: ReplayLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayLedgerStatus) -> bool:
        match self.status:
            case ReplayLedgerStatus.REQUESTED:
                return next_ == ReplayLedgerStatus.GRANTED
            case ReplayLedgerStatus.GRANTED:
                return next_ == ReplayLedgerStatus.REVOKED
            case ReplayLedgerStatus.REVOKED:
                return next_ == ReplayLedgerStatus.EXPIRED
        return False

    def move_to(self, next_: ReplayLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_load(self) -> float:
        return round(self.margin + float(self.grace_days), 2)

    def copy(self) -> ReplayLedger:
        return ReplayLedger(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            column=self.column,
            partition=self.partition,
            grace_days=self.grace_days,
            feature_name=self.feature_name,
            margin=self.margin,
            approved=self.approved,
            timezone=self.timezone,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_replay_ledger(code: str, name: str) -> ReplayLedger:
    """Starts a replay ledger in status requested."""
    return ReplayLedger(
        code=code,
        name=name,
        contact_email="",
        column="",
        partition="",
        grace_days=0,
        feature_name="",
        margin=0.0,
        approved=False,
        timezone="",
        accuracy=0.0,
        status=ReplayLedgerStatus.REQUESTED,
    )


class ReplayLedgerRule(Protocol):
    """A rule a replay ledger must pass. Check returns its problems, or none."""

    def check(self, item: ReplayLedger) -> list[str]: ...


@dataclass
class ReplayLedgerColumnLengthRule:
    max_length: int

    def check(self, item: ReplayLedger) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayLedgerApprovedGuardRule:
    limit: int

    def check(self, item: ReplayLedger) -> list[str]:
        if item.approved and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while approved"]
        return []


@dataclass
class ReplayLedgerRequiredContactEmailRule:
    message: str

    def check(self, item: ReplayLedger) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayLedgerAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ReplayLedger) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ReplayLedgerValidator:
    """Runs every rule of a replay ledger."""

    rules: list[ReplayLedgerRule]

    def validate(self, item: ReplayLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_ledger_validator() -> ReplayLedgerValidator:
    return ReplayLedgerValidator(
        rules=[ReplayLedgerColumnLengthRule(max_length=16), ReplayLedgerApprovedGuardRule(limit=255), ReplayLedgerRequiredContactEmailRule(message="replay ledger needs a value"), ReplayLedgerAccuracyRangeRule(min=8.5, max=1717.3)],
    )


class ReplayLedgerStore(Protocol):
    """Keeps replay ledgers by code."""

    def find(self, code: str) -> ReplayLedger | None: ...

    def save(self, item: ReplayLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayLedger]: ...


@dataclass
class MemoryReplayLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayLedger]
    order: list[str]

    def find(self, code: str) -> ReplayLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayLedger) -> None:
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

    def list(self) -> list[ReplayLedger]:
        out: list[ReplayLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_ledger_store() -> ReplayLedgerStore:
    return MemoryReplayLedgerStore(items={}, order=[])


@dataclass
class CachedReplayLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayLedgerStore
    entries: dict[str, ReplayLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayLedger]:
        return self.inner.list()


def new_cached_replay_ledger_store(inner: MemoryReplayLedgerStore, ttl: int, clock: Clock) -> ReplayLedgerStore:
    return CachedReplayLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayLedgerQuery:
    """Selects replay ledgers. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayLedger]) -> list[ReplayLedger]:
        matched: list[ReplayLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_ledgers(store: ReplayLedgerStore, query: ReplayLedgerQuery) -> list[ReplayLedger]:
    return query.apply(store.list())


@dataclass
class ReplayLedgerView:
    """How screens and exports show a replay ledger."""

    code: str
    name: str
    contact_email_text: str
    column: str
    partition_text: str
    grace_days: str
    feature_name_text: str
    margin_text: str
    approved: str
    timezone_text: str
    accuracy_text: str
    status_label: str


def to_replay_ledger_view(item: ReplayLedger) -> ReplayLedgerView:
    return ReplayLedgerView(
        code=item.code,
        name=item.name,
        contact_email_text=item.contact_email,
        column=item.column,
        partition_text=item.partition,
        grace_days=str(item.grace_days),
        feature_name_text=item.feature_name,
        margin_text=format(item.margin, ".2f"),
        approved=f"{item.approved}",
        timezone_text=item.timezone,
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_replay_ledger_views(items: list[ReplayLedger]) -> list[ReplayLedgerView]:
    views: list[ReplayLedgerView] = []
    for item in items:
        views.append(to_replay_ledger_view(item))
    return views


def sum_replay_ledger_view(view: ReplayLedgerView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_margin = float(view.margin_text)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_grace_days) + parsed_margin + parsed_accuracy


@dataclass
class ReplayLedgerReport:
    """Totals of replay ledgers by name."""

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


def build_replay_ledger_report(title: str, items: list[ReplayLedger], clock: Clock) -> ReplayLedgerReport:
    groups: dict[str, list[ReplayLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return ReplayLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayLedgerCoordinator:
    """Moves replay ledgers through their life cycle and keeps a journal of what it did."""

    store: ReplayLedgerStore
    validator: ReplayLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_replay_ledger_coordinator(store: ReplayLedgerStore, clock: Clock) -> ReplayLedgerCoordinator:
    return ReplayLedgerCoordinator(
        store=store,
        validator=default_replay_ledger_validator(),
        clock=clock,
        journal=[],
    )


def merge_replay_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_replay_ledger_code(code: str) -> str:
    """Puts a replay ledger code in its canonical RL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RL-"):
        return clean
    return f"RL-{clean.replace(' ', '-')}"
