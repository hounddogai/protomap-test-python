"""Quarantine drafts: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.policy.check_run_metric import CheckRunMetric
from acme_data.domains.quality.check_run.policy.check_run_policy import check_run_policy_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QuarantineDraftStatus(StrEnum):
    """Where a quarantine draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QuarantineDraft:
    """The record of a quarantine draft and its current status."""

    code: str
    title: str
    budget: float
    partition: str
    phone: str
    source: str
    currency: str
    version: int
    capacity: int
    window_days: int
    floor_value: float
    status: QuarantineDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineDraftStatus) -> bool:
        match self.status:
            case QuarantineDraftStatus.REQUESTED:
                return next_ == QuarantineDraftStatus.EXPIRED
            case QuarantineDraftStatus.GRANTED:
                return next_ == QuarantineDraftStatus.REVOKED or next_ == QuarantineDraftStatus.EXPIRED
            case QuarantineDraftStatus.REVOKED:
                return next_ == QuarantineDraftStatus.EXPIRED
        return False

    def move_to(self, next_: QuarantineDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(float(self.version) * self.budget, 2)

    def copy(self) -> QuarantineDraft:
        return QuarantineDraft(
            code=self.code,
            title=self.title,
            budget=self.budget,
            partition=self.partition,
            phone=self.phone,
            source=self.source,
            currency=self.currency,
            version=self.version,
            capacity=self.capacity,
            window_days=self.window_days,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_quarantine_draft(code: str, title: str) -> QuarantineDraft:
    """Starts a quarantine draft in status requested."""
    return QuarantineDraft(
        code=code,
        title=title,
        budget=0.0,
        partition="",
        phone="",
        source="",
        currency="",
        version=0,
        capacity=0,
        window_days=0,
        floor_value=0.0,
        status=QuarantineDraftStatus.REQUESTED,
    )


class QuarantineDraftRule(Protocol):
    """A rule a quarantine draft must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineDraft) -> list[str]: ...


@dataclass
class QuarantineDraftRequiredPhoneRule:
    message: str

    def check(self, item: QuarantineDraft) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineDraftRequiredCodeRule:
    message: str

    def check(self, item: QuarantineDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineDraftBudgetRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineDraft) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class QuarantineDraftValidator:
    """Runs every rule of a quarantine draft."""

    rules: list[QuarantineDraftRule]

    def validate(self, item: QuarantineDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_draft_validator() -> QuarantineDraftValidator:
    return QuarantineDraftValidator(
        rules=[QuarantineDraftRequiredPhoneRule(message="quarantine draft needs a value"), QuarantineDraftRequiredCodeRule(message="quarantine draft needs a value"), QuarantineDraftBudgetRangeRule(min=0.4, max=4587.5)],
    )


class QuarantineDraftStore(Protocol):
    """Keeps quarantine drafts by code."""

    def find(self, code: str) -> QuarantineDraft | None: ...

    def save(self, item: QuarantineDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineDraft]: ...


@dataclass
class MemoryQuarantineDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineDraft]
    order: list[str]

    def find(self, code: str) -> QuarantineDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineDraft) -> None:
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

    def list(self) -> list[QuarantineDraft]:
        out: list[QuarantineDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_draft_store() -> QuarantineDraftStore:
    return MemoryQuarantineDraftStore(items={}, order=[])


@dataclass
class CachedQuarantineDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineDraftStore
    entries: dict[str, QuarantineDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineDraft]:
        return self.inner.list()


def new_cached_quarantine_draft_store(
    inner: MemoryQuarantineDraftStore,
    ttl: int,
    clock: Clock,
) -> QuarantineDraftStore:
    return CachedQuarantineDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineDraftQuery:
    """Selects quarantine drafts. Empty fields match all."""

    source: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineDraft]) -> list[QuarantineDraft]:
        matched: list[QuarantineDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_drafts(store: QuarantineDraftStore, query: QuarantineDraftQuery) -> list[QuarantineDraft]:
    return query.apply(store.list())


@dataclass
class QuarantineDraftManager:
    """Moves quarantine drafts through their life cycle and keeps a journal of what it did."""

    store: QuarantineDraftStore
    validator: QuarantineDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineDraftStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineDraftStatus.EXPIRED)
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


def new_quarantine_draft_manager(store: QuarantineDraftStore, clock: Clock) -> QuarantineDraftManager:
    return QuarantineDraftManager(
        store=store,
        validator=default_quarantine_draft_validator(),
        clock=clock,
        journal=[],
    )


def quarantine_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_quarantine_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_check_run_metrics_for_draft(items: list[CheckRunMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_quarantine_drafts_from_metric(items: list[CheckRunMetric]) -> list[QuarantineDraft]:
    out: list[QuarantineDraft] = []
    for item in items:
        derived = new_quarantine_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_quarantine_draft(item: QuarantineDraft) -> float:
    return check_run_policy_weight(6, True)
