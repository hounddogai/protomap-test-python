"""Pending budget preferences: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingBudgetPreferenceStatus(StrEnum):
    """Where a pending budget preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingBudgetPreference:
    """The record of a pending budget preference and its current status."""

    code: str
    name: str
    category: str
    expires_at: int
    country: str
    bytes_scanned: int
    accuracy: float
    discount: float
    maximum: float
    tags: list[str]
    status: PendingBudgetPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingBudgetPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingBudgetPreferenceStatus) -> bool:
        match self.status:
            case PendingBudgetPreferenceStatus.PROPOSED:
                match next_:
                    case PendingBudgetPreferenceStatus.APPROVED | PendingBudgetPreferenceStatus.REJECTED:
                        return True
                return False
            case PendingBudgetPreferenceStatus.APPROVED:
                return next_ == PendingBudgetPreferenceStatus.REJECTED or next_ == PendingBudgetPreferenceStatus.WITHDRAWN
            case PendingBudgetPreferenceStatus.REJECTED:
                match next_:
                    case PendingBudgetPreferenceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingBudgetPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending budget preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.bytes_scanned) + self.accuracy, 2)

    def copy(self) -> PendingBudgetPreference:
        return PendingBudgetPreference(
            code=self.code,
            name=self.name,
            category=self.category,
            expires_at=self.expires_at,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            accuracy=self.accuracy,
            discount=self.discount,
            maximum=self.maximum,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_budget_preference(code: str, name: str) -> PendingBudgetPreference:
    """Starts a pending budget preference in status proposed."""
    return PendingBudgetPreference(
        code=code,
        name=name,
        category="",
        expires_at=0,
        country="",
        bytes_scanned=0,
        accuracy=0.0,
        discount=0.0,
        maximum=0.0,
        tags=[],
        status=PendingBudgetPreferenceStatus.PROPOSED,
    )


class PendingBudgetPreferenceRule(Protocol):
    """A rule a pending budget preference must pass. Check returns its problems, or none."""

    def check(self, item: PendingBudgetPreference) -> list[str]: ...


@dataclass
class PendingBudgetPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: PendingBudgetPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingBudgetPreferenceRequiredNameRule:
    message: str

    def check(self, item: PendingBudgetPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingBudgetPreferenceNameLengthRule:
    max_length: int

    def check(self, item: PendingBudgetPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingBudgetPreferenceValidator:
    """Runs every rule of a pending budget preference."""

    rules: list[PendingBudgetPreferenceRule]

    def validate(self, item: PendingBudgetPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingBudgetPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingBudgetPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_budget_preference_validator() -> PendingBudgetPreferenceValidator:
    return PendingBudgetPreferenceValidator(
        rules=[PendingBudgetPreferenceCodeLengthRule(max_length=80), PendingBudgetPreferenceRequiredNameRule(message="pending budget preference needs an entry"), PendingBudgetPreferenceNameLengthRule(max_length=16)],
    )


class PendingBudgetPreferenceStore(Protocol):
    """Keeps pending budget preferences by code."""

    def find(self, code: str) -> PendingBudgetPreference | None: ...

    def save(self, item: PendingBudgetPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingBudgetPreference]: ...


@dataclass
class MemoryPendingBudgetPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingBudgetPreference]
    order: list[str]

    def find(self, code: str) -> PendingBudgetPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingBudgetPreference) -> None:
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

    def list(self) -> list[PendingBudgetPreference]:
        out: list[PendingBudgetPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_budget_preference_store() -> PendingBudgetPreferenceStore:
    return MemoryPendingBudgetPreferenceStore(items={}, order=[])


@dataclass
class CachedPendingBudgetPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingBudgetPreferenceStore
    entries: dict[str, PendingBudgetPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingBudgetPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingBudgetPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingBudgetPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingBudgetPreference]:
        return self.inner.list()


def new_cached_pending_budget_preference_store(
    inner: MemoryPendingBudgetPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PendingBudgetPreferenceStore:
    return CachedPendingBudgetPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingBudgetPreferenceQuery:
    """Selects pending budget preferences. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingBudgetPreference) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingBudgetPreference]) -> list[PendingBudgetPreference]:
        matched: list[PendingBudgetPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_budget_preferences(
    store: PendingBudgetPreferenceStore,
    query: PendingBudgetPreferenceQuery,
) -> list[PendingBudgetPreference]:
    return query.apply(store.list())


@dataclass
class PendingBudgetPreferenceReport:
    """Totals of pending budget preferences by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_pending_budget_preference_report(
    title: str,
    items: list[PendingBudgetPreference],
    clock: Clock,
) -> PendingBudgetPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingBudgetPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingBudgetPreferenceWorkflow:
    """Moves pending budget preferences through their life cycle and keeps a journal of what it did."""

    store: PendingBudgetPreferenceStore
    validator: PendingBudgetPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending budget preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingBudgetPreferenceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending budget preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingBudgetPreferenceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_pending_budget_preference_workflow(
    store: PendingBudgetPreferenceStore,
    clock: Clock,
) -> PendingBudgetPreferenceWorkflow:
    return PendingBudgetPreferenceWorkflow(
        store=store,
        validator=default_pending_budget_preference_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_budget_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-budget-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_budget_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27145.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27145.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_pending_budget_preference(score: float) -> str:
    """Names the band a pending budget preference score falls in."""
    if score < 31.9:
        return "ok"
    if score < 95.9:
        return "low"
    if score < 97.2:
        return "medium"
    return "high"


def normalize_pending_budget_preference_code(code: str) -> str:
    """Puts a pending budget preference code in its canonical PBP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PBP-"):
        return clean
    return f"PBP-{clean.replace(' ', '-')}"
