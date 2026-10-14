"""Notebook budgets: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.record_item.parameter_baseline import classify_parameter_baseline
from acme_data.domains.notebooks.parameter.record_item.parameter_ledger import ParameterLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookBudgetStatus(StrEnum):
    """Where a notebook budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookBudget:
    """One notebook budget, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    updated_at: int
    description: str
    revision: int
    currency: str
    source: str
    sample_rate: float
    status: NotebookBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookBudgetStatus) -> bool:
        match self.status:
            case NotebookBudgetStatus.PROPOSED:
                return next_ == NotebookBudgetStatus.REJECTED or next_ == NotebookBudgetStatus.WITHDRAWN
            case NotebookBudgetStatus.APPROVED:
                return next_ == NotebookBudgetStatus.REJECTED
            case NotebookBudgetStatus.REJECTED:
                match next_:
                    case NotebookBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) - float(self.created_at), 2)

    def copy(self) -> NotebookBudget:
        return NotebookBudget(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            updated_at=self.updated_at,
            description=self.description,
            revision=self.revision,
            currency=self.currency,
            source=self.source,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_notebook_budget(code: str, label: str) -> NotebookBudget:
    """Starts a notebook budget in status proposed."""
    return NotebookBudget(
        code=code,
        label=label,
        created_at=0,
        updated_at=0,
        description="",
        revision=0,
        currency="",
        source="",
        sample_rate=0.0,
        status=NotebookBudgetStatus.PROPOSED,
    )


class NotebookBudgetRule(Protocol):
    """A rule a notebook budget must pass. Check returns its problems, or none."""

    def check(self, item: NotebookBudget) -> list[str]: ...


@dataclass
class NotebookBudgetRequiredLabelRule:
    message: str

    def check(self, item: NotebookBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBudgetRequiredCodeRule:
    message: str

    def check(self, item: NotebookBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBudgetRequiredDescriptionRule:
    message: str

    def check(self, item: NotebookBudget) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBudgetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: NotebookBudget) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class NotebookBudgetRequiredCurrencyRule:
    message: str

    def check(self, item: NotebookBudget) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBudgetCodePrefixRule:
    prefix: str

    def check(self, item: NotebookBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookBudgetValidator:
    """Runs every rule of a notebook budget."""

    rules: list[NotebookBudgetRule]

    def validate(self, item: NotebookBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_budget_validator() -> NotebookBudgetValidator:
    return NotebookBudgetValidator(
        rules=[NotebookBudgetRequiredLabelRule(message="notebook budget needs an entry"), NotebookBudgetRequiredCodeRule(message="notebook budget needs this field"), NotebookBudgetRequiredDescriptionRule(message="notebook budget needs an entry"), NotebookBudgetCreatedAtRangeRule(min=64, max=80), NotebookBudgetRequiredCurrencyRule(message="notebook budget needs an entry"), NotebookBudgetCodePrefixRule(prefix="ACM")],
    )


class NotebookBudgetStore(Protocol):
    """Keeps notebook budgets by code."""

    def find(self, code: str) -> NotebookBudget | None: ...

    def save(self, item: NotebookBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookBudget]: ...


@dataclass
class MemoryNotebookBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookBudget]
    order: list[str]

    def find(self, code: str) -> NotebookBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookBudget) -> None:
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

    def list(self) -> list[NotebookBudget]:
        out: list[NotebookBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_budget_store() -> NotebookBudgetStore:
    return MemoryNotebookBudgetStore(items={}, order=[])


@dataclass
class CachedNotebookBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookBudgetStore
    entries: dict[str, NotebookBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookBudget]:
        return self.inner.list()


def new_cached_notebook_budget_store(
    inner: MemoryNotebookBudgetStore,
    ttl: int,
    clock: Clock,
) -> NotebookBudgetStore:
    return CachedNotebookBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookBudgetQuery:
    """Selects notebook budgets. Empty fields match all."""

    source: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookBudget]) -> list[NotebookBudget]:
        matched: list[NotebookBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_budgets(store: NotebookBudgetStore, query: NotebookBudgetQuery) -> list[NotebookBudget]:
    return query.apply(store.list())


@dataclass
class NotebookBudgetReport:
    """Totals of notebook budgets by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_notebook_budget_report(title: str, items: list[NotebookBudget], clock: Clock) -> NotebookBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return NotebookBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def notebook_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19610.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19610.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_notebook_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def notebook_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_parameter_ledgers_for_budget(items: list[ParameterLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_notebook_budgets_from_ledger(items: list[ParameterLedger]) -> list[NotebookBudget]:
    out: list[NotebookBudget] = []
    for item in items:
        derived = new_notebook_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_notebook_budget(item: NotebookBudget) -> str:
    return classify_parameter_baseline(item.weighted_exposure())
