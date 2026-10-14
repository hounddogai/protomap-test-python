"""Capped budget overrides: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.plan.chargeback_proposal import chargeback_proposal_weight
from acme_data.domains.costops.chargeback.plan.primary_chargeback_plan import PrimaryChargebackPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CappedBudgetOverrideStatus(StrEnum):
    """Where a capped budget override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedBudgetOverride:
    """One capped budget override, with what the planners need to act on it."""

    code: str
    title: str
    partition: str
    sample_rate: float
    locale: str
    attributes: dict[str, str]
    expires_at: int
    row_count: int
    drift: float
    category: str
    status: CappedBudgetOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBudgetOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedBudgetOverrideStatus) -> bool:
        match self.status:
            case CappedBudgetOverrideStatus.NEW:
                return next_ == CappedBudgetOverrideStatus.RUNNING
            case CappedBudgetOverrideStatus.QUEUED:
                match next_:
                    case CappedBudgetOverrideStatus.DONE:
                        return True
                return False
            case CappedBudgetOverrideStatus.RUNNING:
                match next_:
                    case CappedBudgetOverrideStatus.DONE | CappedBudgetOverrideStatus.FAILED:
                        return True
                return False
            case CappedBudgetOverrideStatus.DONE:
                return next_ == CappedBudgetOverrideStatus.FAILED
        return False

    def move_to(self, next_: CappedBudgetOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped budget override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.row_count) - self.drift, 2)

    def copy(self) -> CappedBudgetOverride:
        return CappedBudgetOverride(
            code=self.code,
            title=self.title,
            partition=self.partition,
            sample_rate=self.sample_rate,
            locale=self.locale,
            attributes=self.attributes,
            expires_at=self.expires_at,
            row_count=self.row_count,
            drift=self.drift,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_budget_override(code: str, title: str) -> CappedBudgetOverride:
    """Starts a capped budget override in status new."""
    return CappedBudgetOverride(
        code=code,
        title=title,
        partition="",
        sample_rate=0.0,
        locale="",
        attributes={},
        expires_at=0,
        row_count=0,
        drift=0.0,
        category="",
        status=CappedBudgetOverrideStatus.NEW,
    )


class CappedBudgetOverrideRule(Protocol):
    """A rule a capped budget override must pass. Check returns its problems, or none."""

    def check(self, item: CappedBudgetOverride) -> list[str]: ...


@dataclass
class CappedBudgetOverrideTitleLengthRule:
    max_length: int

    def check(self, item: CappedBudgetOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBudgetOverrideRequiredPartitionRule:
    message: str

    def check(self, item: CappedBudgetOverride) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedBudgetOverrideRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CappedBudgetOverride) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedBudgetOverrideLocaleLengthRule:
    max_length: int

    def check(self, item: CappedBudgetOverride) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBudgetOverrideRequiredLocaleRule:
    message: str

    def check(self, item: CappedBudgetOverride) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedBudgetOverrideValidator:
    """Runs every rule of a capped budget override."""

    rules: list[CappedBudgetOverrideRule]

    def validate(self, item: CappedBudgetOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedBudgetOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedBudgetOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_budget_override_validator() -> CappedBudgetOverrideValidator:
    return CappedBudgetOverrideValidator(
        rules=[CappedBudgetOverrideTitleLengthRule(max_length=3600), CappedBudgetOverrideRequiredPartitionRule(message="capped budget override needs a value"), CappedBudgetOverrideRowCountRangeRule(min=3600, max=86400), CappedBudgetOverrideLocaleLengthRule(max_length=32), CappedBudgetOverrideRequiredLocaleRule(message="capped budget override needs an entry")],
    )


class CappedBudgetOverrideStore(Protocol):
    """Keeps capped budget overrides by code."""

    def find(self, code: str) -> CappedBudgetOverride | None: ...

    def save(self, item: CappedBudgetOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedBudgetOverride]: ...


@dataclass
class MemoryCappedBudgetOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedBudgetOverride]
    order: list[str]

    def find(self, code: str) -> CappedBudgetOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedBudgetOverride) -> None:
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

    def list(self) -> list[CappedBudgetOverride]:
        out: list[CappedBudgetOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_budget_override_store() -> CappedBudgetOverrideStore:
    return MemoryCappedBudgetOverrideStore(items={}, order=[])


@dataclass
class CachedCappedBudgetOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedBudgetOverrideStore
    entries: dict[str, CappedBudgetOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedBudgetOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedBudgetOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedBudgetOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedBudgetOverride]:
        return self.inner.list()


def new_cached_capped_budget_override_store(
    inner: MemoryCappedBudgetOverrideStore,
    ttl: int,
    clock: Clock,
) -> CappedBudgetOverrideStore:
    return CachedCappedBudgetOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedBudgetOverrideQuery:
    """Selects capped budget overrides. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedBudgetOverride) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedBudgetOverride]) -> list[CappedBudgetOverride]:
        matched: list[CappedBudgetOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_budget_overrides(
    store: CappedBudgetOverrideStore,
    query: CappedBudgetOverrideQuery,
) -> list[CappedBudgetOverride]:
    return query.apply(store.list())


@dataclass
class CappedBudgetOverrideDesk:
    """Moves capped budget overrides through their life cycle and keeps a journal of what it did."""

    store: CappedBudgetOverrideStore
    validator: CappedBudgetOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped budget override {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedBudgetOverrideStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped budget override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedBudgetOverrideStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_capped_budget_override_desk(store: CappedBudgetOverrideStore, clock: Clock) -> CappedBudgetOverrideDesk:
    return CappedBudgetOverrideDesk(
        store=store,
        validator=default_capped_budget_override_validator(),
        clock=clock,
        journal=[],
    )


def capped_budget_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_budget_override_code(code: str) -> str:
    """Puts a capped budget override code in its canonical CBO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CBO-"):
        return clean
    return f"CBO-{clean.replace(' ', '-')}"


def summarize_primary_chargeback_plans_for_override(items: list[PrimaryChargebackPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_capped_budget_overrides_from_plan(items: list[PrimaryChargebackPlan]) -> list[CappedBudgetOverride]:
    out: list[CappedBudgetOverride] = []
    for item in items:
        derived = new_capped_budget_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_capped_budget_override(item: CappedBudgetOverride) -> float:
    return chargeback_proposal_weight(1, True)
