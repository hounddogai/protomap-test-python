"""Schedule drafts: the record, its validation rules, stores, reports, workflow, and policies."""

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


class ScheduleDraftStatus(StrEnum):
    """Where a schedule draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduleDraft:
    """The record of a schedule draft and its current status."""

    code: str
    title: str
    expires_at: int
    retries: int
    phone: str
    revision: int
    unit: str
    timezone: str
    status: ScheduleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleDraftStatus) -> bool:
        match self.status:
            case ScheduleDraftStatus.REQUESTED:
                match next_:
                    case ScheduleDraftStatus.GRANTED | ScheduleDraftStatus.EXPIRED:
                        return True
                return False
            case ScheduleDraftStatus.GRANTED:
                match next_:
                    case ScheduleDraftStatus.REVOKED | ScheduleDraftStatus.EXPIRED:
                        return True
                return False
            case ScheduleDraftStatus.REVOKED:
                return next_ == ScheduleDraftStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'schedule draft'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.revision) + float(self.expires_at), 2)

    def copy(self) -> ScheduleDraft:
        return ScheduleDraft(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            retries=self.retries,
            phone=self.phone,
            revision=self.revision,
            unit=self.unit,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_schedule_draft(code: str, title: str) -> ScheduleDraft:
    """Starts a schedule draft in status requested."""
    return ScheduleDraft(
        code=code,
        title=title,
        expires_at=0,
        retries=0,
        phone="",
        revision=0,
        unit="",
        timezone="",
        status=ScheduleDraftStatus.REQUESTED,
    )


class ScheduleDraftRule(Protocol):
    """A rule a schedule draft must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleDraft) -> list[str]: ...


@dataclass
class ScheduleDraftPhoneLengthRule:
    max_length: int

    def check(self, item: ScheduleDraft) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleDraftRequiredCodeRule:
    message: str

    def check(self, item: ScheduleDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleDraftCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleDraftAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduleDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class ScheduleDraftRequiredUnitRule:
    message: str

    def check(self, item: ScheduleDraft) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleDraftValidator:
    """Runs every rule of a schedule draft."""

    rules: list[ScheduleDraftRule]

    def validate(self, item: ScheduleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_draft_validator() -> ScheduleDraftValidator:
    return ScheduleDraftValidator(
        rules=[ScheduleDraftPhoneLengthRule(max_length=64), ScheduleDraftRequiredCodeRule(message="schedule draft needs a value"), ScheduleDraftCodeLengthRule(max_length=64), ScheduleDraftAllowedTitleRule(allowed=["capped"]), ScheduleDraftRequiredUnitRule(message="schedule draft needs this field")],
    )


class ScheduleDraftStore(Protocol):
    """Keeps schedule drafts by code."""

    def find(self, code: str) -> ScheduleDraft | None: ...

    def save(self, item: ScheduleDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleDraft]: ...


@dataclass
class MemoryScheduleDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleDraft]
    order: list[str]

    def find(self, code: str) -> ScheduleDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleDraft) -> None:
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

    def list(self) -> list[ScheduleDraft]:
        out: list[ScheduleDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_draft_store() -> ScheduleDraftStore:
    return MemoryScheduleDraftStore(items={}, order=[])


@dataclass
class CachedScheduleDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleDraftStore
    entries: dict[str, ScheduleDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleDraft]:
        return self.inner.list()


def new_cached_schedule_draft_store(inner: MemoryScheduleDraftStore, ttl: int, clock: Clock) -> ScheduleDraftStore:
    return CachedScheduleDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleDraftQuery:
    """Selects schedule drafts. Empty fields match all."""

    unit: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleDraft]) -> list[ScheduleDraft]:
        matched: list[ScheduleDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_drafts(store: ScheduleDraftStore, query: ScheduleDraftQuery) -> list[ScheduleDraft]:
    return query.apply(store.list())


@dataclass
class ScheduleDraftReport:
    """Totals of schedule drafts by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_schedule_draft_report(title: str, items: list[ScheduleDraft], clock: Clock) -> ScheduleDraftReport:
    groups: dict[str, list[ScheduleDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ScheduleDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleDraftCoordinator:
    """Moves schedule drafts through their life cycle and keeps a journal of what it did."""

    store: ScheduleDraftStore
    validator: ScheduleDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleDraftStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleDraftStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_schedule_draft_coordinator(store: ScheduleDraftStore, clock: Clock) -> ScheduleDraftCoordinator:
    return ScheduleDraftCoordinator(
        store=store,
        validator=default_schedule_draft_validator(),
        clock=clock,
        journal=[],
    )


def schedule_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12026.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12026.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_schedule_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
