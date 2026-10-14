"""Batched notebook rules: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.summary.rolling_cell_run_summary import (
    RollingCellRunSummary,
    classify_rolling_cell_run_summary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedNotebookRuleStatus(StrEnum):
    """Where a batched notebook rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedNotebookRule:
    """A batched notebook rule. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    source: str
    accuracy: float
    margin: float
    budget: float
    updated_at: int
    limit: int
    minimum: float
    status: BatchedNotebookRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedNotebookRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedNotebookRuleStatus) -> bool:
        match self.status:
            case BatchedNotebookRuleStatus.REQUESTED:
                match next_:
                    case BatchedNotebookRuleStatus.GRANTED | BatchedNotebookRuleStatus.REVOKED:
                        return True
                return False
            case BatchedNotebookRuleStatus.GRANTED:
                return next_ == BatchedNotebookRuleStatus.REVOKED
            case BatchedNotebookRuleStatus.REVOKED:
                match next_:
                    case BatchedNotebookRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedNotebookRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched notebook rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'batched notebook rule'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.minimum * float(self.attempts), 2)

    def copy(self) -> BatchedNotebookRule:
        return BatchedNotebookRule(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            source=self.source,
            accuracy=self.accuracy,
            margin=self.margin,
            budget=self.budget,
            updated_at=self.updated_at,
            limit=self.limit,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_notebook_rule(code: str, title: str) -> BatchedNotebookRule:
    """Starts a batched notebook rule in status requested."""
    return BatchedNotebookRule(
        code=code,
        title=title,
        attempts=0,
        source="",
        accuracy=0.0,
        margin=0.0,
        budget=0.0,
        updated_at=0,
        limit=0,
        minimum=0.0,
        status=BatchedNotebookRuleStatus.REQUESTED,
    )


class BatchedNotebookRuleRule(Protocol):
    """A rule a batched notebook rule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedNotebookRule) -> list[str]: ...


@dataclass
class BatchedNotebookRuleMarginRangeRule:
    min: float
    max: float

    def check(self, item: BatchedNotebookRule) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedNotebookRuleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: BatchedNotebookRule) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class BatchedNotebookRuleRequiredSourceRule:
    message: str

    def check(self, item: BatchedNotebookRule) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedNotebookRuleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedNotebookRule) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class BatchedNotebookRuleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BatchedNotebookRule) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class BatchedNotebookRuleValidator:
    """Runs every rule of a batched notebook rule."""

    rules: list[BatchedNotebookRuleRule]

    def validate(self, item: BatchedNotebookRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedNotebookRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedNotebookRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_notebook_rule_validator() -> BatchedNotebookRuleValidator:
    return BatchedNotebookRuleValidator(
        rules=[BatchedNotebookRuleMarginRangeRule(min=5.6, max=1038.4), BatchedNotebookRuleAttemptsRangeRule(min=64, max=120), BatchedNotebookRuleRequiredSourceRule(message="batched notebook rule needs a value"), BatchedNotebookRuleBudgetRangeRule(min=6.5, max=4491.1), BatchedNotebookRuleAccuracyRangeRule(min=5.3, max=4191.1)],
    )


class BatchedNotebookRuleStore(Protocol):
    """Keeps batched notebook rules by code."""

    def find(self, code: str) -> BatchedNotebookRule | None: ...

    def save(self, item: BatchedNotebookRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedNotebookRule]: ...


@dataclass
class MemoryBatchedNotebookRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedNotebookRule]
    order: list[str]

    def find(self, code: str) -> BatchedNotebookRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedNotebookRule) -> None:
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

    def list(self) -> list[BatchedNotebookRule]:
        out: list[BatchedNotebookRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_notebook_rule_store() -> BatchedNotebookRuleStore:
    return MemoryBatchedNotebookRuleStore(items={}, order=[])


@dataclass
class CachedBatchedNotebookRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedNotebookRuleStore
    entries: dict[str, BatchedNotebookRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedNotebookRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedNotebookRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedNotebookRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedNotebookRule]:
        return self.inner.list()


def new_cached_batched_notebook_rule_store(
    inner: MemoryBatchedNotebookRuleStore,
    ttl: int,
    clock: Clock,
) -> BatchedNotebookRuleStore:
    return CachedBatchedNotebookRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedNotebookRuleQuery:
    """Selects batched notebook rules. Empty fields match all."""

    source: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedNotebookRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedNotebookRule]) -> list[BatchedNotebookRule]:
        matched: list[BatchedNotebookRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_notebook_rules(
    store: BatchedNotebookRuleStore,
    query: BatchedNotebookRuleQuery,
) -> list[BatchedNotebookRule]:
    return query.apply(store.list())


class BatchedNotebookRuleAdjuster(Protocol):
    """One step of the batched notebook rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedNotebookRule, value: float) -> float: ...


@dataclass
class MinimumBatchedNotebookRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedNotebookRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceBatchedNotebookRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: BatchedNotebookRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedNotebookRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedNotebookRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBatchedNotebookRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedNotebookRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedNotebookRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedNotebookRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedNotebookRuleAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: BatchedNotebookRule, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class BatchedNotebookRuleEngine:
    """Runs the batched notebook rule steps in order and keeps a trace of each."""

    steps: list[BatchedNotebookRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedNotebookRule) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedNotebookRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_notebook_rule_engine(flags: Registry) -> BatchedNotebookRuleEngine:
    return BatchedNotebookRuleEngine(
        steps=[MinimumBatchedNotebookRuleAdjuster(minimum=30.7), SourceBatchedNotebookRuleAdjuster(factors={"north": 1.35}), FlaggedBatchedNotebookRuleAdjuster(flags=flags, flag="batched-notebook-rule-rolling", percent=-0.1), PercentBatchedNotebookRuleAdjuster(percent=-15.6), RoundingBatchedNotebookRuleAdjuster(step=0.25), BatchedNotebookRuleAccuracyOffsetAdjuster(weight=1.83)],
        trace=[],
        floor=1.1,
        ceiling=91024.1,
    )


@dataclass
class BatchedNotebookRuleView:
    """How screens and exports show a batched notebook rule."""

    code: str
    title: str
    attempts_text: str
    source: str
    accuracy_text: str
    margin_text: str
    budget: str
    updated_at_text: str
    limit: str
    minimum: str
    status_label: str


def to_batched_notebook_rule_view(item: BatchedNotebookRule) -> BatchedNotebookRuleView:
    return BatchedNotebookRuleView(
        code=item.code,
        title=item.title,
        attempts_text=str(item.attempts),
        source=item.source,
        accuracy_text=format(item.accuracy, ".2f"),
        margin_text=format(item.margin, ".2f"),
        budget=format(item.budget, ".2f"),
        updated_at_text=str(item.updated_at),
        limit=str(item.limit),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_notebook_rule_views(items: list[BatchedNotebookRule]) -> list[BatchedNotebookRuleView]:
    views: list[BatchedNotebookRuleView] = []
    for item in items:
        views.append(to_batched_notebook_rule_view(item))
    return views


def sum_batched_notebook_rule_view(view: BatchedNotebookRuleView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_accuracy = float(view.accuracy_text)
    parsed_margin = float(view.margin_text)
    return float(parsed_attempts) + parsed_accuracy + parsed_margin


@dataclass
class BatchedNotebookRuleService:
    """Moves batched notebook rules through their life cycle and keeps a journal of what it did."""

    store: BatchedNotebookRuleStore
    validator: BatchedNotebookRuleValidator
    clock: Clock
    journal: list[str]
    engine: BatchedNotebookRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched notebook rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedNotebookRuleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched notebook rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedNotebookRuleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched notebook rule {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_notebook_rule_service(
    store: BatchedNotebookRuleStore,
    clock: Clock,
    flags: Registry,
) -> BatchedNotebookRuleService:
    return BatchedNotebookRuleService(
        store=store,
        validator=default_batched_notebook_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_notebook_rule_engine(flags),
    )


def batched_notebook_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def batched_notebook_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56243.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56243.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_notebook_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_cell_run_summaries_for_rule(items: list[RollingCellRunSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_batched_notebook_rules_from_summary(items: list[RollingCellRunSummary]) -> list[BatchedNotebookRule]:
    out: list[BatchedNotebookRule] = []
    for item in items:
        derived = new_batched_notebook_rule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_batched_notebook_rule(item: BatchedNotebookRule) -> str:
    return classify_rolling_cell_run_summary(item.weighted_exposure())
