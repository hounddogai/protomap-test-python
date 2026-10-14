"""Weighted rollback drafts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class WeightedRollbackDraftStatus(StrEnum):
    """Where a weighted rollback draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedRollbackDraft:
    """One weighted rollback draft, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    discount: float
    capacity: int
    status: WeightedRollbackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRollbackDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedRollbackDraftStatus) -> bool:
        match self.status:
            case WeightedRollbackDraftStatus.NEW:
                return next_ == WeightedRollbackDraftStatus.RUNNING
            case WeightedRollbackDraftStatus.QUEUED:
                match next_:
                    case WeightedRollbackDraftStatus.RUNNING:
                        return True
                return False
            case WeightedRollbackDraftStatus.RUNNING:
                match next_:
                    case WeightedRollbackDraftStatus.FAILED:
                        return True
                return False
            case WeightedRollbackDraftStatus.DONE:
                return next_ == WeightedRollbackDraftStatus.FAILED
        return False

    def move_to(self, next_: WeightedRollbackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted rollback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.capacity) - self.discount, 2)

    def copy(self) -> WeightedRollbackDraft:
        return WeightedRollbackDraft(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            discount=self.discount,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_rollback_draft(code: str, label: str) -> WeightedRollbackDraft:
    """Starts a weighted rollback draft in status new."""
    return WeightedRollbackDraft(
        code=code,
        label=label,
        attributes={},
        discount=0.0,
        capacity=0,
        status=WeightedRollbackDraftStatus.NEW,
    )


class WeightedRollbackDraftRule(Protocol):
    """A rule a weighted rollback draft must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRollbackDraft) -> list[str]: ...


@dataclass
class WeightedRollbackDraftRequiredLabelRule:
    message: str

    def check(self, item: WeightedRollbackDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRollbackDraftCodeLengthRule:
    max_length: int

    def check(self, item: WeightedRollbackDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRollbackDraftLabelLengthRule:
    max_length: int

    def check(self, item: WeightedRollbackDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRollbackDraftCodePrefixRule:
    prefix: str

    def check(self, item: WeightedRollbackDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedRollbackDraftRequiredCodeRule:
    message: str

    def check(self, item: WeightedRollbackDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRollbackDraftValidator:
    """Runs every rule of a weighted rollback draft."""

    rules: list[WeightedRollbackDraftRule]

    def validate(self, item: WeightedRollbackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedRollbackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRollbackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_rollback_draft_validator() -> WeightedRollbackDraftValidator:
    return WeightedRollbackDraftValidator(
        rules=[WeightedRollbackDraftRequiredLabelRule(message="weighted rollback draft needs an entry"), WeightedRollbackDraftCodeLengthRule(max_length=1000), WeightedRollbackDraftLabelLengthRule(max_length=64), WeightedRollbackDraftCodePrefixRule(prefix="X"), WeightedRollbackDraftRequiredCodeRule(message="weighted rollback draft needs an entry")],
    )


class WeightedRollbackDraftStore(Protocol):
    """Keeps weighted rollback drafts by code."""

    def find(self, code: str) -> WeightedRollbackDraft | None: ...

    def save(self, item: WeightedRollbackDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedRollbackDraft]: ...


@dataclass
class MemoryWeightedRollbackDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedRollbackDraft]
    order: list[str]

    def find(self, code: str) -> WeightedRollbackDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedRollbackDraft) -> None:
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

    def list(self) -> list[WeightedRollbackDraft]:
        out: list[WeightedRollbackDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_rollback_draft_store() -> WeightedRollbackDraftStore:
    return MemoryWeightedRollbackDraftStore(items={}, order=[])


@dataclass
class CachedWeightedRollbackDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedRollbackDraftStore
    entries: dict[str, WeightedRollbackDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedRollbackDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedRollbackDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedRollbackDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedRollbackDraft]:
        return self.inner.list()


def new_cached_weighted_rollback_draft_store(
    inner: MemoryWeightedRollbackDraftStore,
    ttl: int,
    clock: Clock,
) -> WeightedRollbackDraftStore:
    return CachedWeightedRollbackDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedRollbackDraftQuery:
    """Selects weighted rollback drafts. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedRollbackDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedRollbackDraft]) -> list[WeightedRollbackDraft]:
        matched: list[WeightedRollbackDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_rollback_drafts(
    store: WeightedRollbackDraftStore,
    query: WeightedRollbackDraftQuery,
) -> list[WeightedRollbackDraft]:
    return query.apply(store.list())


@dataclass
class WeightedRollbackDraftView:
    """How screens and exports show a weighted rollback draft."""

    code: str
    label: str
    discount_text: str
    capacity_text: str
    status_label: str


def to_weighted_rollback_draft_view(item: WeightedRollbackDraft) -> WeightedRollbackDraftView:
    return WeightedRollbackDraftView(
        code=item.code,
        label=truncate(item.label, 80),
        discount_text=format(item.discount, ".2f"),
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_rollback_draft_views(items: list[WeightedRollbackDraft]) -> list[WeightedRollbackDraftView]:
    views: list[WeightedRollbackDraftView] = []
    for item in items:
        views.append(to_weighted_rollback_draft_view(item))
    return views


def sum_weighted_rollback_draft_view(view: WeightedRollbackDraftView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_capacity = int(view.capacity_text)
    return parsed_discount + float(parsed_capacity)


@dataclass
class WeightedRollbackDraftManager:
    """Moves weighted rollback drafts through their life cycle and keeps a journal of what it did."""

    store: WeightedRollbackDraftStore
    validator: WeightedRollbackDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted rollback draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedRollbackDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted rollback draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedRollbackDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_weighted_rollback_draft_manager(
    store: WeightedRollbackDraftStore,
    clock: Clock,
) -> WeightedRollbackDraftManager:
    return WeightedRollbackDraftManager(
        store=store,
        validator=default_weighted_rollback_draft_validator(),
        clock=clock,
        journal=[],
    )


def weighted_rollback_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def weighted_rollback_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62442.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62442.0:
            break
        spent += amount
        accepted += 1
    return accepted
