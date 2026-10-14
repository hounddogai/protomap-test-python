"""Pending guardrail budgets: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingGuardrailBudgetStatus(StrEnum):
    """Where a pending guardrail budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingGuardrailBudget:
    """A pending guardrail budget as the guardrail team keeps it."""

    code: str
    title: str
    budget: float
    bytes_scanned: int
    dataset_id: str
    rate: float
    amount: float
    approved: bool
    status: PendingGuardrailBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingGuardrailBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingGuardrailBudgetStatus) -> bool:
        match self.status:
            case PendingGuardrailBudgetStatus.IDLE:
                match next_:
                    case PendingGuardrailBudgetStatus.READY | PendingGuardrailBudgetStatus.STOPPED:
                        return True
                return False
            case PendingGuardrailBudgetStatus.WARMING:
                match next_:
                    case PendingGuardrailBudgetStatus.READY | PendingGuardrailBudgetStatus.DRAINING:
                        return True
                return False
            case PendingGuardrailBudgetStatus.READY:
                match next_:
                    case PendingGuardrailBudgetStatus.DRAINING | PendingGuardrailBudgetStatus.STOPPED:
                        return True
                return False
            case PendingGuardrailBudgetStatus.DRAINING:
                match next_:
                    case PendingGuardrailBudgetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingGuardrailBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending guardrail budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending guardrail budget'} {self.code}"

    def net_value(self) -> float:
        return round(self.rate + self.budget, 2)

    def copy(self) -> PendingGuardrailBudget:
        return PendingGuardrailBudget(
            code=self.code,
            title=self.title,
            budget=self.budget,
            bytes_scanned=self.bytes_scanned,
            dataset_id=self.dataset_id,
            rate=self.rate,
            amount=self.amount,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_guardrail_budget(code: str, title: str) -> PendingGuardrailBudget:
    """Starts a pending guardrail budget in status idle."""
    return PendingGuardrailBudget(
        code=code,
        title=title,
        budget=0.0,
        bytes_scanned=0,
        dataset_id="",
        rate=0.0,
        amount=0.0,
        approved=False,
        status=PendingGuardrailBudgetStatus.IDLE,
    )


class PendingGuardrailBudgetRule(Protocol):
    """A rule a pending guardrail budget must pass. Check returns its problems, or none."""

    def check(self, item: PendingGuardrailBudget) -> list[str]: ...


@dataclass
class PendingGuardrailBudgetCodePrefixRule:
    prefix: str

    def check(self, item: PendingGuardrailBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingGuardrailBudgetAmountRangeRule:
    min: float
    max: float

    def check(self, item: PendingGuardrailBudget) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class PendingGuardrailBudgetRequiredTitleRule:
    message: str

    def check(self, item: PendingGuardrailBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGuardrailBudgetValidator:
    """Runs every rule of a pending guardrail budget."""

    rules: list[PendingGuardrailBudgetRule]

    def validate(self, item: PendingGuardrailBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingGuardrailBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingGuardrailBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_guardrail_budget_validator() -> PendingGuardrailBudgetValidator:
    return PendingGuardrailBudgetValidator(
        rules=[PendingGuardrailBudgetCodePrefixRule(prefix="ACM"), PendingGuardrailBudgetAmountRangeRule(min=0.6, max=56.0), PendingGuardrailBudgetRequiredTitleRule(message="pending guardrail budget needs this field")],
    )


class PendingGuardrailBudgetStore(Protocol):
    """Keeps pending guardrail budgets by code."""

    def find(self, code: str) -> PendingGuardrailBudget | None: ...

    def save(self, item: PendingGuardrailBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingGuardrailBudget]: ...


@dataclass
class MemoryPendingGuardrailBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingGuardrailBudget]
    order: list[str]

    def find(self, code: str) -> PendingGuardrailBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingGuardrailBudget) -> None:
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

    def list(self) -> list[PendingGuardrailBudget]:
        out: list[PendingGuardrailBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_guardrail_budget_store() -> PendingGuardrailBudgetStore:
    return MemoryPendingGuardrailBudgetStore(items={}, order=[])


@dataclass
class CachedPendingGuardrailBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingGuardrailBudgetStore
    entries: dict[str, PendingGuardrailBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingGuardrailBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingGuardrailBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingGuardrailBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingGuardrailBudget]:
        return self.inner.list()


def new_cached_pending_guardrail_budget_store(
    inner: MemoryPendingGuardrailBudgetStore,
    ttl: int,
    clock: Clock,
) -> PendingGuardrailBudgetStore:
    return CachedPendingGuardrailBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingGuardrailBudgetQuery:
    """Selects pending guardrail budgets. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingGuardrailBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingGuardrailBudget]) -> list[PendingGuardrailBudget]:
        matched: list[PendingGuardrailBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_guardrail_budgets(
    store: PendingGuardrailBudgetStore,
    query: PendingGuardrailBudgetQuery,
) -> list[PendingGuardrailBudget]:
    return query.apply(store.list())


@dataclass
class PendingGuardrailBudgetReport:
    """Totals of pending guardrail budgets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_pending_guardrail_budget_report(
    title: str,
    items: list[PendingGuardrailBudget],
    clock: Clock,
) -> PendingGuardrailBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingGuardrailBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_guardrail_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_pending_guardrail_budget_code(code: str) -> str:
    """Puts a pending guardrail budget code in its canonical PGB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PGB-"):
        return clean
    return f"PGB-{clean.replace(' ', '-')}"


def merge_pending_guardrail_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_guardrail_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
