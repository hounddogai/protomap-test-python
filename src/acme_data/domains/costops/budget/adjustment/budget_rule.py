"""Budget rules: the record, its validation rules, stores, reports, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.score.budget_item import BudgetItem
from acme_data.domains.costops.budget.score.budget_score import budget_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetRuleStatus(StrEnum):
    """Where a budget rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BudgetRule:
    """A budget rule as the budget team keeps it."""

    code: str
    title: str
    external_ref: str
    column: str
    expires_at: int
    ceiling: float
    ends_at: int
    archived: bool
    status: BudgetRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetRuleStatus) -> bool:
        match self.status:
            case BudgetRuleStatus.REQUESTED:
                match next_:
                    case BudgetRuleStatus.REVOKED:
                        return True
                return False
            case BudgetRuleStatus.GRANTED:
                return next_ == BudgetRuleStatus.REVOKED
            case BudgetRuleStatus.REVOKED:
                match next_:
                    case BudgetRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.expires_at) - self.ceiling, 2)

    def copy(self) -> BudgetRule:
        return BudgetRule(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            column=self.column,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            ends_at=self.ends_at,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_budget_rule(code: str, title: str) -> BudgetRule:
    """Starts a budget rule in status requested."""
    return BudgetRule(
        code=code,
        title=title,
        external_ref="",
        column="",
        expires_at=0,
        ceiling=0.0,
        ends_at=0,
        archived=False,
        status=BudgetRuleStatus.REQUESTED,
    )


class BudgetRuleRule(Protocol):
    """A rule a budget rule must pass. Check returns its problems, or none."""

    def check(self, item: BudgetRule) -> list[str]: ...


@dataclass
class BudgetRuleCodePrefixRule:
    prefix: str

    def check(self, item: BudgetRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetRuleRequiredTitleRule:
    message: str

    def check(self, item: BudgetRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetRuleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BudgetRule) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetRuleValidator:
    """Runs every rule of a budget rule."""

    rules: list[BudgetRuleRule]

    def validate(self, item: BudgetRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_rule_validator() -> BudgetRuleValidator:
    return BudgetRuleValidator(
        rules=[BudgetRuleCodePrefixRule(prefix="X"), BudgetRuleRequiredTitleRule(message="budget rule needs an entry"), BudgetRuleEndsAtRangeRule(min=16, max=1000)],
    )


class BudgetRuleStore(Protocol):
    """Keeps budget rules by code."""

    def find(self, code: str) -> BudgetRule | None: ...

    def save(self, item: BudgetRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetRule]: ...


@dataclass
class MemoryBudgetRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetRule]
    order: list[str]

    def find(self, code: str) -> BudgetRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetRule) -> None:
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

    def list(self) -> list[BudgetRule]:
        out: list[BudgetRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_rule_store() -> BudgetRuleStore:
    return MemoryBudgetRuleStore(items={}, order=[])


@dataclass
class CachedBudgetRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetRuleStore
    entries: dict[str, BudgetRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetRule]:
        return self.inner.list()


def new_cached_budget_rule_store(inner: MemoryBudgetRuleStore, ttl: int, clock: Clock) -> BudgetRuleStore:
    return CachedBudgetRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetRuleQuery:
    """Selects budget rules. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetRule]) -> list[BudgetRule]:
        matched: list[BudgetRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_rules(store: BudgetRuleStore, query: BudgetRuleQuery) -> list[BudgetRule]:
    return query.apply(store.list())


@dataclass
class BudgetRuleReport:
    """Totals of budget rules by title."""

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


def build_budget_rule_report(title: str, items: list[BudgetRule], clock: Clock) -> BudgetRuleReport:
    groups: dict[str, list[BudgetRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return BudgetRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BudgetRuleWorkflow:
    """Moves budget rules through their life cycle and keeps a journal of what it did."""

    store: BudgetRuleStore
    validator: BudgetRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetRuleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetRuleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_budget_rule_workflow(store: BudgetRuleStore, clock: Clock) -> BudgetRuleWorkflow:
    return BudgetRuleWorkflow(store=store, validator=default_budget_rule_validator(), clock=clock, journal=[])


def budget_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22443.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22443.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_budget_rule_code(code: str) -> str:
    """Puts a budget rule code in its canonical BR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BR-"):
        return clean
    return f"BR-{clean.replace(' ', '-')}"


def budget_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_budget_items_for_rule(items: list[BudgetItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_budget_rules_from_item(items: list[BudgetItem]) -> list[BudgetRule]:
    out: list[BudgetRule] = []
    for item in items:
        derived = new_budget_rule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_budget_rule(item: BudgetRule) -> float:
    return budget_score_weight(7, True)
