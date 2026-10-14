"""Pending consent budgets: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingConsentBudgetStatus(StrEnum):
    """Where a pending consent budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingConsentBudget:
    """A pending consent budget as the consent team keeps it."""

    code: str
    label: str
    reviewer: str
    ends_at: int
    version: int
    model_id: str
    unit: str
    status: PendingConsentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsentBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingConsentBudgetStatus) -> bool:
        match self.status:
            case PendingConsentBudgetStatus.NEW:
                return next_ == PendingConsentBudgetStatus.RUNNING or next_ == PendingConsentBudgetStatus.FAILED
            case PendingConsentBudgetStatus.QUEUED:
                return next_ == PendingConsentBudgetStatus.DONE
            case PendingConsentBudgetStatus.RUNNING:
                return next_ == PendingConsentBudgetStatus.DONE
            case PendingConsentBudgetStatus.DONE:
                return next_ == PendingConsentBudgetStatus.FAILED
        return False

    def move_to(self, next_: PendingConsentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consent budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.version), 2)

    def copy(self) -> PendingConsentBudget:
        return PendingConsentBudget(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            version=self.version,
            model_id=self.model_id,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_consent_budget(code: str, label: str) -> PendingConsentBudget:
    """Starts a pending consent budget in status new."""
    return PendingConsentBudget(
        code=code,
        label=label,
        reviewer="",
        ends_at=0,
        version=0,
        model_id="",
        unit="",
        status=PendingConsentBudgetStatus.NEW,
    )


class PendingConsentBudgetRule(Protocol):
    """A rule a pending consent budget must pass. Check returns its problems, or none."""

    def check(self, item: PendingConsentBudget) -> list[str]: ...


@dataclass
class PendingConsentBudgetRequiredLabelRule:
    message: str

    def check(self, item: PendingConsentBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentBudgetRequiredModelIdRule:
    message: str

    def check(self, item: PendingConsentBudget) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentBudgetCodeLengthRule:
    max_length: int

    def check(self, item: PendingConsentBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConsentBudgetRequiredCodeRule:
    message: str

    def check(self, item: PendingConsentBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentBudgetRequiredReviewerRule:
    message: str

    def check(self, item: PendingConsentBudget) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingConsentBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class PendingConsentBudgetValidator:
    """Runs every rule of a pending consent budget."""

    rules: list[PendingConsentBudgetRule]

    def validate(self, item: PendingConsentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingConsentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConsentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_consent_budget_validator() -> PendingConsentBudgetValidator:
    return PendingConsentBudgetValidator(
        rules=[PendingConsentBudgetRequiredLabelRule(message="pending consent budget needs an entry"), PendingConsentBudgetRequiredModelIdRule(message="pending consent budget needs this field"), PendingConsentBudgetCodeLengthRule(max_length=16), PendingConsentBudgetRequiredCodeRule(message="pending consent budget needs this field"), PendingConsentBudgetRequiredReviewerRule(message="pending consent budget needs this field"), PendingConsentBudgetAllowedCodeRule(allowed=["adaptive", "batched"])],
    )


class PendingConsentBudgetStore(Protocol):
    """Keeps pending consent budgets by code."""

    def find(self, code: str) -> PendingConsentBudget | None: ...

    def save(self, item: PendingConsentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsentBudget]: ...


@dataclass
class MemoryPendingConsentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsentBudget]
    order: list[str]

    def find(self, code: str) -> PendingConsentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsentBudget) -> None:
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

    def list(self) -> list[PendingConsentBudget]:
        out: list[PendingConsentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consent_budget_store() -> PendingConsentBudgetStore:
    return MemoryPendingConsentBudgetStore(items={}, order=[])


@dataclass
class CachedPendingConsentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsentBudgetStore
    entries: dict[str, PendingConsentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsentBudget]:
        return self.inner.list()


def new_cached_pending_consent_budget_store(
    inner: MemoryPendingConsentBudgetStore,
    ttl: int,
    clock: Clock,
) -> PendingConsentBudgetStore:
    return CachedPendingConsentBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsentBudgetQuery:
    """Selects pending consent budgets. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsentBudget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsentBudget]) -> list[PendingConsentBudget]:
        matched: list[PendingConsentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consent_budgets(
    store: PendingConsentBudgetStore,
    query: PendingConsentBudgetQuery,
) -> list[PendingConsentBudget]:
    return query.apply(store.list())


@dataclass
class PendingConsentBudgetReport:
    """Totals of pending consent budgets by unit."""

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


def build_pending_consent_budget_report(
    title: str,
    items: list[PendingConsentBudget],
    clock: Clock,
) -> PendingConsentBudgetReport:
    groups: dict[str, list[PendingConsentBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingConsentBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return PendingConsentBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_consent_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41302.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41302.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_pending_consent_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_consent_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
