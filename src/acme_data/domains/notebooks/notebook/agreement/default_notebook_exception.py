"""Default notebook exceptions: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class DefaultNotebookExceptionStatus(StrEnum):
    """Where a default notebook exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultNotebookException:
    """One default notebook exception, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    ends_at: int
    attempts: int
    status: DefaultNotebookExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultNotebookExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultNotebookExceptionStatus) -> bool:
        match self.status:
            case DefaultNotebookExceptionStatus.PLANNED:
                return next_ == DefaultNotebookExceptionStatus.CANCELLED
            case DefaultNotebookExceptionStatus.SCHEDULED:
                return next_ == DefaultNotebookExceptionStatus.CANCELLED
            case DefaultNotebookExceptionStatus.IN_PROGRESS:
                match next_:
                    case DefaultNotebookExceptionStatus.COMPLETED | DefaultNotebookExceptionStatus.CANCELLED:
                        return True
                return False
            case DefaultNotebookExceptionStatus.COMPLETED:
                match next_:
                    case DefaultNotebookExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultNotebookExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default notebook exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'default notebook exception'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) - float(self.attempts), 2)

    def copy(self) -> DefaultNotebookException:
        return DefaultNotebookException(
            code=self.code,
            name=self.name,
            currency=self.currency,
            ends_at=self.ends_at,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_notebook_exception(code: str, name: str) -> DefaultNotebookException:
    """Starts a default notebook exception in status planned."""
    return DefaultNotebookException(
        code=code,
        name=name,
        currency="",
        ends_at=0,
        attempts=0,
        status=DefaultNotebookExceptionStatus.PLANNED,
    )


class DefaultNotebookExceptionRule(Protocol):
    """A rule a default notebook exception must pass. Check returns its problems, or none."""

    def check(self, item: DefaultNotebookException) -> list[str]: ...


@dataclass
class DefaultNotebookExceptionCodeLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookExceptionCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookException) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookExceptionCodePrefixRule:
    prefix: str

    def check(self, item: DefaultNotebookException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultNotebookExceptionAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultNotebookException) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultNotebookExceptionValidator:
    """Runs every rule of a default notebook exception."""

    rules: list[DefaultNotebookExceptionRule]

    def validate(self, item: DefaultNotebookException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultNotebookException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultNotebookException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_notebook_exception_validator() -> DefaultNotebookExceptionValidator:
    return DefaultNotebookExceptionValidator(
        rules=[DefaultNotebookExceptionCodeLengthRule(max_length=64), DefaultNotebookExceptionCurrencyLengthRule(max_length=64), DefaultNotebookExceptionCodePrefixRule(prefix="X"), DefaultNotebookExceptionAttemptsRangeRule(min=255, max=3600)],
    )


class DefaultNotebookExceptionStore(Protocol):
    """Keeps default notebook exceptions by code."""

    def find(self, code: str) -> DefaultNotebookException | None: ...

    def save(self, item: DefaultNotebookException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultNotebookException]: ...


@dataclass
class MemoryDefaultNotebookExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultNotebookException]
    order: list[str]

    def find(self, code: str) -> DefaultNotebookException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultNotebookException) -> None:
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

    def list(self) -> list[DefaultNotebookException]:
        out: list[DefaultNotebookException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_notebook_exception_store() -> DefaultNotebookExceptionStore:
    return MemoryDefaultNotebookExceptionStore(items={}, order=[])


@dataclass
class CachedDefaultNotebookExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultNotebookExceptionStore
    entries: dict[str, DefaultNotebookException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultNotebookException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultNotebookException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultNotebookException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultNotebookException]:
        return self.inner.list()


def new_cached_default_notebook_exception_store(
    inner: MemoryDefaultNotebookExceptionStore,
    ttl: int,
    clock: Clock,
) -> DefaultNotebookExceptionStore:
    return CachedDefaultNotebookExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultNotebookExceptionQuery:
    """Selects default notebook exceptions. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultNotebookException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultNotebookException]) -> list[DefaultNotebookException]:
        matched: list[DefaultNotebookException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_notebook_exceptions(
    store: DefaultNotebookExceptionStore,
    query: DefaultNotebookExceptionQuery,
) -> list[DefaultNotebookException]:
    return query.apply(store.list())


@dataclass
class DefaultNotebookExceptionView:
    """How screens and exports show a default notebook exception."""

    code: str
    name: str
    currency: str
    ends_at_text: str
    attempts: str
    status_label: str


def to_default_notebook_exception_view(item: DefaultNotebookException) -> DefaultNotebookExceptionView:
    return DefaultNotebookExceptionView(
        code=item.code,
        name=item.name,
        currency=item.currency,
        ends_at_text=str(item.ends_at),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_default_notebook_exception_views(
    items: list[DefaultNotebookException],
) -> list[DefaultNotebookExceptionView]:
    views: list[DefaultNotebookExceptionView] = []
    for item in items:
        views.append(to_default_notebook_exception_view(item))
    return views


def sum_default_notebook_exception_view(view: DefaultNotebookExceptionView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_ends_at) + float(parsed_attempts)


@dataclass
class DefaultNotebookExceptionCoordinator:
    """Moves default notebook exceptions through their life cycle and keeps a journal of what it did."""

    store: DefaultNotebookExceptionStore
    validator: DefaultNotebookExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default notebook exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultNotebookExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default notebook exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultNotebookExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_notebook_exception_coordinator(
    store: DefaultNotebookExceptionStore,
    clock: Clock,
) -> DefaultNotebookExceptionCoordinator:
    return DefaultNotebookExceptionCoordinator(
        store=store,
        validator=default_default_notebook_exception_validator(),
        clock=clock,
        journal=[],
    )


def default_notebook_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def default_notebook_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_notebook_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22299.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22299.0:
            break
        spent += amount
        accepted += 1
    return accepted
