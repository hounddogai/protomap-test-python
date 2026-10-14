"""Strict consent budgets: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictConsentBudgetStatus(StrEnum):
    """Where a strict consent budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictConsentBudget:
    """One strict consent budget, with what the planners need to act on it."""

    code: str
    label: str
    partition: str
    pinned: bool
    score: float
    attempts: int
    capacity: int
    freshness_hours: int
    status: StrictConsentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsentBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictConsentBudgetStatus) -> bool:
        match self.status:
            case StrictConsentBudgetStatus.DRAFT:
                return next_ == StrictConsentBudgetStatus.ACTIVE or next_ == StrictConsentBudgetStatus.SUSPENDED
            case StrictConsentBudgetStatus.PENDING:
                match next_:
                    case StrictConsentBudgetStatus.SUSPENDED:
                        return True
                return False
            case StrictConsentBudgetStatus.ACTIVE:
                match next_:
                    case StrictConsentBudgetStatus.SUSPENDED | StrictConsentBudgetStatus.CLOSED:
                        return True
                return False
            case StrictConsentBudgetStatus.SUSPENDED:
                match next_:
                    case StrictConsentBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConsentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consent budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict consent budget'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.capacity) + float(self.attempts), 2)

    def copy(self) -> StrictConsentBudget:
        return StrictConsentBudget(
            code=self.code,
            label=self.label,
            partition=self.partition,
            pinned=self.pinned,
            score=self.score,
            attempts=self.attempts,
            capacity=self.capacity,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_consent_budget(code: str, label: str) -> StrictConsentBudget:
    """Starts a strict consent budget in status draft."""
    return StrictConsentBudget(
        code=code,
        label=label,
        partition="",
        pinned=False,
        score=0.0,
        attempts=0,
        capacity=0,
        freshness_hours=0,
        status=StrictConsentBudgetStatus.DRAFT,
    )


class StrictConsentBudgetRule(Protocol):
    """A rule a strict consent budget must pass. Check returns its problems, or none."""

    def check(self, item: StrictConsentBudget) -> list[str]: ...


@dataclass
class StrictConsentBudgetScoreRangeRule:
    min: float
    max: float

    def check(self, item: StrictConsentBudget) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictConsentBudgetPartitionLengthRule:
    max_length: int

    def check(self, item: StrictConsentBudget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsentBudgetAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: StrictConsentBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is stale"]
        return []


@dataclass
class StrictConsentBudgetValidator:
    """Runs every rule of a strict consent budget."""

    rules: list[StrictConsentBudgetRule]

    def validate(self, item: StrictConsentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictConsentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConsentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_consent_budget_validator() -> StrictConsentBudgetValidator:
    return StrictConsentBudgetValidator(
        rules=[StrictConsentBudgetScoreRangeRule(min=0.8, max=3809.3), StrictConsentBudgetPartitionLengthRule(max_length=3600), StrictConsentBudgetAllowedPartitionRule(allowed=["weighted", "scheduled", "tiered"])],
    )


class StrictConsentBudgetStore(Protocol):
    """Keeps strict consent budgets by code."""

    def find(self, code: str) -> StrictConsentBudget | None: ...

    def save(self, item: StrictConsentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConsentBudget]: ...


@dataclass
class MemoryStrictConsentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConsentBudget]
    order: list[str]

    def find(self, code: str) -> StrictConsentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConsentBudget) -> None:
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

    def list(self) -> list[StrictConsentBudget]:
        out: list[StrictConsentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_consent_budget_store() -> StrictConsentBudgetStore:
    return MemoryStrictConsentBudgetStore(items={}, order=[])


@dataclass
class CachedStrictConsentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConsentBudgetStore
    entries: dict[str, StrictConsentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConsentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConsentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConsentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConsentBudget]:
        return self.inner.list()


def new_cached_strict_consent_budget_store(
    inner: MemoryStrictConsentBudgetStore,
    ttl: int,
    clock: Clock,
) -> StrictConsentBudgetStore:
    return CachedStrictConsentBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConsentBudgetQuery:
    """Selects strict consent budgets. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConsentBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConsentBudget]) -> list[StrictConsentBudget]:
        matched: list[StrictConsentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_consent_budgets(
    store: StrictConsentBudgetStore,
    query: StrictConsentBudgetQuery,
) -> list[StrictConsentBudget]:
    return query.apply(store.list())


class StrictConsentBudgetStep(Protocol):
    """One step of the strict consent budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConsentBudget, value: float) -> float: ...


@dataclass
class RoundingStrictConsentBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictConsentBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelStrictConsentBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictConsentBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictConsentBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictConsentBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictConsentBudgetEngine:
    """Runs the strict consent budget steps in order and keeps a trace of each."""

    steps: list[StrictConsentBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictConsentBudget) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictConsentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_consent_budget_engine() -> StrictConsentBudgetEngine:
    return StrictConsentBudgetEngine(
        steps=[RoundingStrictConsentBudgetAdjuster(step=0.1), LabelStrictConsentBudgetAdjuster(factors={"online": 0.84}), PercentStrictConsentBudgetAdjuster(percent=9.1)],
        trace=[],
        floor=4.8,
        ceiling=8335.3,
    )


@dataclass
class StrictConsentBudgetReport:
    """Totals of strict consent budgets by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_strict_consent_budget_report(
    title: str,
    items: list[StrictConsentBudget],
    clock: Clock,
) -> StrictConsentBudgetReport:
    groups: dict[str, list[StrictConsentBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictConsentBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return StrictConsentBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictConsentBudgetDesk:
    """Moves strict consent budgets through their life cycle and keeps a journal of what it did."""

    store: StrictConsentBudgetStore
    validator: StrictConsentBudgetValidator
    clock: Clock
    journal: list[str]
    engine: StrictConsentBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consent budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictConsentBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consent budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictConsentBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consent budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_strict_consent_budget_desk(store: StrictConsentBudgetStore, clock: Clock) -> StrictConsentBudgetDesk:
    return StrictConsentBudgetDesk(
        store=store,
        validator=default_strict_consent_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_consent_budget_engine(),
    )


def strict_consent_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_strict_consent_budget(score: float) -> str:
    """Names the band a strict consent budget score falls in."""
    if score < 64.2:
        return "high"
    if score < 81.9:
        return "critical"
    return "ok"


def strict_consent_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
