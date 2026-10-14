"""Scheduled quarantine notices: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledQuarantineNoticeStatus(StrEnum):
    """Where a scheduled quarantine notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledQuarantineNotice:
    """A scheduled quarantine notice. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    limit: int
    owner_team: str
    status: ScheduledQuarantineNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineNoticeStatus) -> bool:
        match self.status:
            case ScheduledQuarantineNoticeStatus.CREATED:
                return next_ == ScheduledQuarantineNoticeStatus.VALIDATED or next_ == ScheduledQuarantineNoticeStatus.RETIRED
            case ScheduledQuarantineNoticeStatus.VALIDATED:
                match next_:
                    case ScheduledQuarantineNoticeStatus.PUBLISHED:
                        return True
                return False
            case ScheduledQuarantineNoticeStatus.PUBLISHED:
                match next_:
                    case ScheduledQuarantineNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQuarantineNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> ScheduledQuarantineNotice:
        return ScheduledQuarantineNotice(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            limit=self.limit,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_quarantine_notice(code: str, name: str) -> ScheduledQuarantineNotice:
    """Starts a scheduled quarantine notice in status created."""
    return ScheduledQuarantineNotice(
        code=code,
        name=name,
        feature_name="",
        limit=0,
        owner_team="",
        status=ScheduledQuarantineNoticeStatus.CREATED,
    )


class ScheduledQuarantineNoticeRule(Protocol):
    """A rule a scheduled quarantine notice must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQuarantineNotice) -> list[str]: ...


@dataclass
class ScheduledQuarantineNoticeRequiredCodeRule:
    message: str

    def check(self, item: ScheduledQuarantineNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQuarantineNoticeOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineNotice) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineNoticeRequiredOwnerTeamRule:
    message: str

    def check(self, item: ScheduledQuarantineNotice) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQuarantineNoticeValidator:
    """Runs every rule of a scheduled quarantine notice."""

    rules: list[ScheduledQuarantineNoticeRule]

    def validate(self, item: ScheduledQuarantineNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledQuarantineNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQuarantineNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_quarantine_notice_validator() -> ScheduledQuarantineNoticeValidator:
    return ScheduledQuarantineNoticeValidator(
        rules=[ScheduledQuarantineNoticeRequiredCodeRule(message="scheduled quarantine notice needs an entry"), ScheduledQuarantineNoticeOwnerTeamLengthRule(max_length=80), ScheduledQuarantineNoticeRequiredOwnerTeamRule(message="scheduled quarantine notice needs an entry")],
    )


class ScheduledQuarantineNoticeStore(Protocol):
    """Keeps scheduled quarantine notices by code."""

    def find(self, code: str) -> ScheduledQuarantineNotice | None: ...

    def save(self, item: ScheduledQuarantineNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQuarantineNotice]: ...


@dataclass
class MemoryScheduledQuarantineNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQuarantineNotice]
    order: list[str]

    def find(self, code: str) -> ScheduledQuarantineNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQuarantineNotice) -> None:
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

    def list(self) -> list[ScheduledQuarantineNotice]:
        out: list[ScheduledQuarantineNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_quarantine_notice_store() -> ScheduledQuarantineNoticeStore:
    return MemoryScheduledQuarantineNoticeStore(items={}, order=[])


@dataclass
class CachedScheduledQuarantineNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQuarantineNoticeStore
    entries: dict[str, ScheduledQuarantineNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQuarantineNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQuarantineNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQuarantineNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQuarantineNotice]:
        return self.inner.list()


def new_cached_scheduled_quarantine_notice_store(
    inner: MemoryScheduledQuarantineNoticeStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQuarantineNoticeStore:
    return CachedScheduledQuarantineNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQuarantineNoticeQuery:
    """Selects scheduled quarantine notices. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQuarantineNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQuarantineNotice]) -> list[ScheduledQuarantineNotice]:
        matched: list[ScheduledQuarantineNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_quarantine_notices(
    store: ScheduledQuarantineNoticeStore,
    query: ScheduledQuarantineNoticeQuery,
) -> list[ScheduledQuarantineNotice]:
    return query.apply(store.list())


@dataclass
class ScheduledQuarantineNoticeReport:
    """Totals of scheduled quarantine notices by owner team."""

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


def build_scheduled_quarantine_notice_report(
    title: str,
    items: list[ScheduledQuarantineNotice],
    clock: Clock,
) -> ScheduledQuarantineNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledQuarantineNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledQuarantineNoticeWorkflow:
    """Moves scheduled quarantine notices through their life cycle and keeps a journal of what it did."""

    store: ScheduledQuarantineNoticeStore
    validator: ScheduledQuarantineNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledQuarantineNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledQuarantineNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_scheduled_quarantine_notice_workflow(
    store: ScheduledQuarantineNoticeStore,
    clock: Clock,
) -> ScheduledQuarantineNoticeWorkflow:
    return ScheduledQuarantineNoticeWorkflow(
        store=store,
        validator=default_scheduled_quarantine_notice_validator(),
        clock=clock,
        journal=[],
    )


def classify_scheduled_quarantine_notice(score: float) -> str:
    """Names the band a scheduled quarantine notice score falls in."""
    if score < 3.3:
        return "elevated"
    if score < 22.1:
        return "minimal"
    if score < 48.1:
        return "low"
    if score < 69.6:
        return "medium"
    return "critical"


def scheduled_quarantine_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81193.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81193.0:
            break
        spent += amount
        accepted += 1
    return accepted
