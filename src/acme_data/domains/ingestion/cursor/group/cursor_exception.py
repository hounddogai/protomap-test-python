"""Cursor exceptions: the record, its validation rules, stores, reports, workflow, and policies."""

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


class CursorExceptionStatus(StrEnum):
    """Where a cursor exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CursorException:
    """A cursor exception. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    window_days: int
    expires_at: int
    retries: int
    checksum: str
    status: CursorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CursorExceptionStatus) -> bool:
        match self.status:
            case CursorExceptionStatus.PROPOSED:
                match next_:
                    case CursorExceptionStatus.APPROVED | CursorExceptionStatus.REJECTED:
                        return True
                return False
            case CursorExceptionStatus.APPROVED:
                match next_:
                    case CursorExceptionStatus.WITHDRAWN:
                        return True
                return False
            case CursorExceptionStatus.REJECTED:
                return next_ == CursorExceptionStatus.WITHDRAWN
        return False

    def move_to(self, next_: CursorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'cursor exception'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.retries), 2)

    def copy(self) -> CursorException:
        return CursorException(
            code=self.code,
            name=self.name,
            description=self.description,
            window_days=self.window_days,
            expires_at=self.expires_at,
            retries=self.retries,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_exception(code: str, name: str) -> CursorException:
    """Starts a cursor exception in status proposed."""
    return CursorException(
        code=code,
        name=name,
        description="",
        window_days=0,
        expires_at=0,
        retries=0,
        checksum="",
        status=CursorExceptionStatus.PROPOSED,
    )


class CursorExceptionRule(Protocol):
    """A rule a cursor exception must pass. Check returns its problems, or none."""

    def check(self, item: CursorException) -> list[str]: ...


@dataclass
class CursorExceptionNameLengthRule:
    max_length: int

    def check(self, item: CursorException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorExceptionDescriptionLengthRule:
    max_length: int

    def check(self, item: CursorException) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorExceptionRequiredDescriptionRule:
    message: str

    def check(self, item: CursorException) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorExceptionRetriesRangeRule:
    min: int
    max: int

    def check(self, item: CursorException) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorExceptionValidator:
    """Runs every rule of a cursor exception."""

    rules: list[CursorExceptionRule]

    def validate(self, item: CursorException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_exception_validator() -> CursorExceptionValidator:
    return CursorExceptionValidator(
        rules=[CursorExceptionNameLengthRule(max_length=32), CursorExceptionDescriptionLengthRule(max_length=64), CursorExceptionRequiredDescriptionRule(message="cursor exception needs a value"), CursorExceptionRetriesRangeRule(min=1000, max=3600)],
    )


class CursorExceptionStore(Protocol):
    """Keeps cursor exceptions by code."""

    def find(self, code: str) -> CursorException | None: ...

    def save(self, item: CursorException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorException]: ...


@dataclass
class MemoryCursorExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorException]
    order: list[str]

    def find(self, code: str) -> CursorException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorException) -> None:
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

    def list(self) -> list[CursorException]:
        out: list[CursorException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_exception_store() -> CursorExceptionStore:
    return MemoryCursorExceptionStore(items={}, order=[])


@dataclass
class CachedCursorExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorExceptionStore
    entries: dict[str, CursorException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorException]:
        return self.inner.list()


def new_cached_cursor_exception_store(
    inner: MemoryCursorExceptionStore,
    ttl: int,
    clock: Clock,
) -> CursorExceptionStore:
    return CachedCursorExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorExceptionQuery:
    """Selects cursor exceptions. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorException]) -> list[CursorException]:
        matched: list[CursorException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_exceptions(store: CursorExceptionStore, query: CursorExceptionQuery) -> list[CursorException]:
    return query.apply(store.list())


@dataclass
class CursorExceptionReport:
    """Totals of cursor exceptions by name."""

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


def build_cursor_exception_report(title: str, items: list[CursorException], clock: Clock) -> CursorExceptionReport:
    groups: dict[str, list[CursorException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return CursorExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorExceptionWorkflow:
    """Moves cursor exceptions through their life cycle and keeps a journal of what it did."""

    store: CursorExceptionStore
    validator: CursorExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_cursor_exception_workflow(store: CursorExceptionStore, clock: Clock) -> CursorExceptionWorkflow:
    return CursorExceptionWorkflow(
        store=store,
        validator=default_cursor_exception_validator(),
        clock=clock,
        journal=[],
    )


def probe_cursor_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def cursor_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30267.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30267.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_cursor_exception_code(code: str) -> str:
    """Puts a cursor exception code in its canonical CE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CE-"):
        return clean
    return f"CE-{clean.replace(' ', '-')}"


def cursor_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
