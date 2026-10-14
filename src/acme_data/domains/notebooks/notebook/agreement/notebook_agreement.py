"""Notebook agreements: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class NotebookAgreementStatus(StrEnum):
    """Where a notebook agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class NotebookAgreement:
    """A notebook agreement. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    batch_size: int
    feature_name: str
    status: NotebookAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: NotebookAgreementStatus) -> bool:
        match self.status:
            case NotebookAgreementStatus.CREATED:
                match next_:
                    case NotebookAgreementStatus.VALIDATED:
                        return True
                return False
            case NotebookAgreementStatus.VALIDATED:
                match next_:
                    case NotebookAgreementStatus.RETIRED:
                        return True
                return False
            case NotebookAgreementStatus.PUBLISHED:
                return next_ == NotebookAgreementStatus.RETIRED
        return False

    def move_to(self, next_: NotebookAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.batch_size) * float(self.expires_at), 2)

    def copy(self) -> NotebookAgreement:
        return NotebookAgreement(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            batch_size=self.batch_size,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_agreement(code: str, title: str) -> NotebookAgreement:
    """Starts a notebook agreement in status created."""
    return NotebookAgreement(
        code=code,
        title=title,
        expires_at=0,
        batch_size=0,
        feature_name="",
        status=NotebookAgreementStatus.CREATED,
    )


class NotebookAgreementRule(Protocol):
    """A rule a notebook agreement must pass. Check returns its problems, or none."""

    def check(self, item: NotebookAgreement) -> list[str]: ...


@dataclass
class NotebookAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class NotebookAgreementTitleLengthRule:
    max_length: int

    def check(self, item: NotebookAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookAgreementCodeLengthRule:
    max_length: int

    def check(self, item: NotebookAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookAgreementValidator:
    """Runs every rule of a notebook agreement."""

    rules: list[NotebookAgreementRule]

    def validate(self, item: NotebookAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_agreement_validator() -> NotebookAgreementValidator:
    return NotebookAgreementValidator(
        rules=[NotebookAgreementAllowedCodeRule(allowed=[]), NotebookAgreementTitleLengthRule(max_length=86400), NotebookAgreementCodeLengthRule(max_length=120)],
    )


class NotebookAgreementStore(Protocol):
    """Keeps notebook agreements by code."""

    def find(self, code: str) -> NotebookAgreement | None: ...

    def save(self, item: NotebookAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookAgreement]: ...


@dataclass
class MemoryNotebookAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookAgreement]
    order: list[str]

    def find(self, code: str) -> NotebookAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookAgreement) -> None:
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

    def list(self) -> list[NotebookAgreement]:
        out: list[NotebookAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_agreement_store() -> NotebookAgreementStore:
    return MemoryNotebookAgreementStore(items={}, order=[])


@dataclass
class CachedNotebookAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookAgreementStore
    entries: dict[str, NotebookAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookAgreement]:
        return self.inner.list()


def new_cached_notebook_agreement_store(
    inner: MemoryNotebookAgreementStore,
    ttl: int,
    clock: Clock,
) -> NotebookAgreementStore:
    return CachedNotebookAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookAgreementQuery:
    """Selects notebook agreements. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookAgreement]) -> list[NotebookAgreement]:
        matched: list[NotebookAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_agreements(
    store: NotebookAgreementStore,
    query: NotebookAgreementQuery,
) -> list[NotebookAgreement]:
    return query.apply(store.list())


@dataclass
class NotebookAgreementView:
    """How screens and exports show a notebook agreement."""

    code_text: str
    title: str
    expires_at: str
    batch_size: str
    feature_name: str
    status_label: str


def to_notebook_agreement_view(item: NotebookAgreement) -> NotebookAgreementView:
    return NotebookAgreementView(
        code_text=item.code,
        title=item.title,
        expires_at=str(item.expires_at),
        batch_size=str(item.batch_size),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_notebook_agreement_views(items: list[NotebookAgreement]) -> list[NotebookAgreementView]:
    views: list[NotebookAgreementView] = []
    for item in items:
        views.append(to_notebook_agreement_view(item))
    return views


def sum_notebook_agreement_view(view: NotebookAgreementView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_expires_at) + float(parsed_batch_size)


@dataclass
class NotebookAgreementManager:
    """Moves notebook agreements through their life cycle and keeps a journal of what it did."""

    store: NotebookAgreementStore
    validator: NotebookAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookAgreementStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookAgreementStatus.RETIRED)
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


def new_notebook_agreement_manager(store: NotebookAgreementStore, clock: Clock) -> NotebookAgreementManager:
    return NotebookAgreementManager(
        store=store,
        validator=default_notebook_agreement_validator(),
        clock=clock,
        journal=[],
    )


def notebook_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17701.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17701.0:
            break
        spent += amount
        accepted += 1
    return accepted


def notebook_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
