"""Access request budgets: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AccessRequestBudgetStatus(StrEnum):
    """Where a access request budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AccessRequestBudget:
    """A access request budget. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    rate: float
    maximum: float
    updated_at: int
    status: AccessRequestBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestBudgetStatus) -> bool:
        match self.status:
            case AccessRequestBudgetStatus.CREATED:
                match next_:
                    case AccessRequestBudgetStatus.RETIRED:
                        return True
                return False
            case AccessRequestBudgetStatus.VALIDATED:
                return next_ == AccessRequestBudgetStatus.PUBLISHED
            case AccessRequestBudgetStatus.PUBLISHED:
                return next_ == AccessRequestBudgetStatus.RETIRED
        return False

    def move_to(self, next_: AccessRequestBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(self.rate - float(self.attempts), 2)

    def copy(self) -> AccessRequestBudget:
        return AccessRequestBudget(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            rate=self.rate,
            maximum=self.maximum,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_access_request_budget(code: str, title: str) -> AccessRequestBudget:
    """Starts a access request budget in status created."""
    return AccessRequestBudget(
        code=code,
        title=title,
        attempts=0,
        rate=0.0,
        maximum=0.0,
        updated_at=0,
        status=AccessRequestBudgetStatus.CREATED,
    )


class AccessRequestBudgetRule(Protocol):
    """A rule a access request budget must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestBudget) -> list[str]: ...


@dataclass
class AccessRequestBudgetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AccessRequestBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class AccessRequestBudgetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestBudget) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestBudgetTitleLengthRule:
    max_length: int

    def check(self, item: AccessRequestBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestBudgetCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestBudgetRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestBudgetValidator:
    """Runs every rule of a access request budget."""

    rules: list[AccessRequestBudgetRule]

    def validate(self, item: AccessRequestBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_budget_validator() -> AccessRequestBudgetValidator:
    return AccessRequestBudgetValidator(
        rules=[AccessRequestBudgetAllowedTitleRule(allowed=["lenient", "lenient", "capped"]), AccessRequestBudgetAttemptsRangeRule(min=32, max=80), AccessRequestBudgetTitleLengthRule(max_length=86400), AccessRequestBudgetCodeLengthRule(max_length=255), AccessRequestBudgetRequiredCodeRule(message="access request budget needs an entry")],
    )


class AccessRequestBudgetStore(Protocol):
    """Keeps access request budgets by code."""

    def find(self, code: str) -> AccessRequestBudget | None: ...

    def save(self, item: AccessRequestBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestBudget]: ...


@dataclass
class MemoryAccessRequestBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestBudget]
    order: list[str]

    def find(self, code: str) -> AccessRequestBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestBudget) -> None:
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

    def list(self) -> list[AccessRequestBudget]:
        out: list[AccessRequestBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_budget_store() -> AccessRequestBudgetStore:
    return MemoryAccessRequestBudgetStore(items={}, order=[])


@dataclass
class CachedAccessRequestBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestBudgetStore
    entries: dict[str, AccessRequestBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestBudget]:
        return self.inner.list()


def new_cached_access_request_budget_store(
    inner: MemoryAccessRequestBudgetStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestBudgetStore:
    return CachedAccessRequestBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestBudgetQuery:
    """Selects access request budgets. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestBudget]) -> list[AccessRequestBudget]:
        matched: list[AccessRequestBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_budgets(
    store: AccessRequestBudgetStore,
    query: AccessRequestBudgetQuery,
) -> list[AccessRequestBudget]:
    return query.apply(store.list())


@dataclass
class AccessRequestBudgetView:
    """How screens and exports show a access request budget."""

    code: str
    title: str
    attempts: str
    rate_text: str
    maximum_text: str
    updated_at: str
    status_label: str


def to_access_request_budget_view(item: AccessRequestBudget) -> AccessRequestBudgetView:
    return AccessRequestBudgetView(
        code=truncate(item.code, 120),
        title=item.title,
        attempts=str(item.attempts),
        rate_text=format(item.rate, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_budget_views(items: list[AccessRequestBudget]) -> list[AccessRequestBudgetView]:
    views: list[AccessRequestBudgetView] = []
    for item in items:
        views.append(to_access_request_budget_view(item))
    return views


def sum_access_request_budget_view(view: AccessRequestBudgetView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_rate = float(view.rate_text)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_attempts) + parsed_rate + parsed_maximum


@dataclass
class AccessRequestBudgetManager:
    """Moves access request budgets through their life cycle and keeps a journal of what it did."""

    store: AccessRequestBudgetStore
    validator: AccessRequestBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestBudgetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestBudgetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_access_request_budget_manager(store: AccessRequestBudgetStore, clock: Clock) -> AccessRequestBudgetManager:
    return AccessRequestBudgetManager(
        store=store,
        validator=default_access_request_budget_validator(),
        clock=clock,
        journal=[],
    )


def access_request_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def access_request_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
