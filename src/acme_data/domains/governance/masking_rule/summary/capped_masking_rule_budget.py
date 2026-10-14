"""Capped masking rule budgets: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.score.masking_rule_score import (
    MaskingRuleScore,
    classify_masking_rule_score,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedMaskingRuleBudgetStatus(StrEnum):
    """Where a capped masking rule budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedMaskingRuleBudget:
    """One capped masking rule budget, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    column: str
    partition: str
    score: float
    priority: int
    created_at: int
    amount: float
    status: CappedMaskingRuleBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMaskingRuleBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedMaskingRuleBudgetStatus) -> bool:
        match self.status:
            case CappedMaskingRuleBudgetStatus.NEW:
                return next_ == CappedMaskingRuleBudgetStatus.FAILED
            case CappedMaskingRuleBudgetStatus.QUEUED:
                match next_:
                    case CappedMaskingRuleBudgetStatus.FAILED:
                        return True
                return False
            case CappedMaskingRuleBudgetStatus.RUNNING:
                match next_:
                    case CappedMaskingRuleBudgetStatus.DONE:
                        return True
                return False
            case CappedMaskingRuleBudgetStatus.DONE:
                return next_ == CappedMaskingRuleBudgetStatus.FAILED
        return False

    def move_to(self, next_: CappedMaskingRuleBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped masking rule budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(self.score - float(self.revision), 2)

    def copy(self) -> CappedMaskingRuleBudget:
        return CappedMaskingRuleBudget(
            code=self.code,
            label=self.label,
            revision=self.revision,
            column=self.column,
            partition=self.partition,
            score=self.score,
            priority=self.priority,
            created_at=self.created_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_masking_rule_budget(code: str, label: str) -> CappedMaskingRuleBudget:
    """Starts a capped masking rule budget in status new."""
    return CappedMaskingRuleBudget(
        code=code,
        label=label,
        revision=0,
        column="",
        partition="",
        score=0.0,
        priority=0,
        created_at=0,
        amount=0.0,
        status=CappedMaskingRuleBudgetStatus.NEW,
    )


class CappedMaskingRuleBudgetRule(Protocol):
    """A rule a capped masking rule budget must pass. Check returns its problems, or none."""

    def check(self, item: CappedMaskingRuleBudget) -> list[str]: ...


@dataclass
class CappedMaskingRuleBudgetPartitionLengthRule:
    max_length: int

    def check(self, item: CappedMaskingRuleBudget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMaskingRuleBudgetPriorityRangeRule:
    min: int
    max: int

    def check(self, item: CappedMaskingRuleBudget) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class CappedMaskingRuleBudgetCodePrefixRule:
    prefix: str

    def check(self, item: CappedMaskingRuleBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedMaskingRuleBudgetRequiredLabelRule:
    message: str

    def check(self, item: CappedMaskingRuleBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMaskingRuleBudgetRequiredPartitionRule:
    message: str

    def check(self, item: CappedMaskingRuleBudget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMaskingRuleBudgetValidator:
    """Runs every rule of a capped masking rule budget."""

    rules: list[CappedMaskingRuleBudgetRule]

    def validate(self, item: CappedMaskingRuleBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedMaskingRuleBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMaskingRuleBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_masking_rule_budget_validator() -> CappedMaskingRuleBudgetValidator:
    return CappedMaskingRuleBudgetValidator(
        rules=[CappedMaskingRuleBudgetPartitionLengthRule(max_length=120), CappedMaskingRuleBudgetPriorityRangeRule(min=16, max=255), CappedMaskingRuleBudgetCodePrefixRule(prefix="X"), CappedMaskingRuleBudgetRequiredLabelRule(message="capped masking rule budget needs an entry"), CappedMaskingRuleBudgetRequiredPartitionRule(message="capped masking rule budget needs an entry")],
    )


class CappedMaskingRuleBudgetStore(Protocol):
    """Keeps capped masking rule budgets by code."""

    def find(self, code: str) -> CappedMaskingRuleBudget | None: ...

    def save(self, item: CappedMaskingRuleBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMaskingRuleBudget]: ...


@dataclass
class MemoryCappedMaskingRuleBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMaskingRuleBudget]
    order: list[str]

    def find(self, code: str) -> CappedMaskingRuleBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMaskingRuleBudget) -> None:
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

    def list(self) -> list[CappedMaskingRuleBudget]:
        out: list[CappedMaskingRuleBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_masking_rule_budget_store() -> CappedMaskingRuleBudgetStore:
    return MemoryCappedMaskingRuleBudgetStore(items={}, order=[])


@dataclass
class CachedCappedMaskingRuleBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMaskingRuleBudgetStore
    entries: dict[str, CappedMaskingRuleBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMaskingRuleBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMaskingRuleBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMaskingRuleBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMaskingRuleBudget]:
        return self.inner.list()


def new_cached_capped_masking_rule_budget_store(
    inner: MemoryCappedMaskingRuleBudgetStore,
    ttl: int,
    clock: Clock,
) -> CappedMaskingRuleBudgetStore:
    return CachedCappedMaskingRuleBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedMaskingRuleBudgetQuery:
    """Selects capped masking rule budgets. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMaskingRuleBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMaskingRuleBudget]) -> list[CappedMaskingRuleBudget]:
        matched: list[CappedMaskingRuleBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_masking_rule_budgets(
    store: CappedMaskingRuleBudgetStore,
    query: CappedMaskingRuleBudgetQuery,
) -> list[CappedMaskingRuleBudget]:
    return query.apply(store.list())


def capped_masking_rule_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def capped_masking_rule_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_capped_masking_rule_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-masking-rule-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_masking_rule_budget_code(code: str) -> str:
    """Puts a capped masking rule budget code in its canonical CMRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CMRB-"):
        return clean
    return f"CMRB-{clean.replace(' ', '-')}"


def summarize_masking_rule_scores_for_budget(items: list[MaskingRuleScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_capped_masking_rule_budgets_from_score(items: list[MaskingRuleScore]) -> list[CappedMaskingRuleBudget]:
    out: list[CappedMaskingRuleBudget] = []
    for item in items:
        derived = new_capped_masking_rule_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_capped_masking_rule_budget(item: CappedMaskingRuleBudget) -> str:
    return classify_masking_rule_score(item.net_total())
