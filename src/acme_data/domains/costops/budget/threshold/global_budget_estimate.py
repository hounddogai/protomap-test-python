"""Global budget estimates: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalBudgetEstimateStatus(StrEnum):
    """Where a global budget estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalBudgetEstimate:
    """A global budget estimate as the budget team keeps it."""

    code: str
    title: str
    category: str
    maximum: float
    approved: bool
    column: str
    locale: str
    limit: int
    status: GlobalBudgetEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBudgetEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalBudgetEstimateStatus) -> bool:
        match self.status:
            case GlobalBudgetEstimateStatus.OPEN:
                match next_:
                    case GlobalBudgetEstimateStatus.IN_REVIEW:
                        return True
                return False
            case GlobalBudgetEstimateStatus.IN_REVIEW:
                return next_ == GlobalBudgetEstimateStatus.ARCHIVED
            case GlobalBudgetEstimateStatus.RESOLVED:
                match next_:
                    case GlobalBudgetEstimateStatus.REOPENED:
                        return True
                return False
            case GlobalBudgetEstimateStatus.REOPENED:
                return next_ == GlobalBudgetEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalBudgetEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global budget estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global budget estimate'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.maximum + float(self.limit), 2)

    def copy(self) -> GlobalBudgetEstimate:
        return GlobalBudgetEstimate(
            code=self.code,
            title=self.title,
            category=self.category,
            maximum=self.maximum,
            approved=self.approved,
            column=self.column,
            locale=self.locale,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_budget_estimate(code: str, title: str) -> GlobalBudgetEstimate:
    """Starts a global budget estimate in status open."""
    return GlobalBudgetEstimate(
        code=code,
        title=title,
        category="",
        maximum=0.0,
        approved=False,
        column="",
        locale="",
        limit=0,
        status=GlobalBudgetEstimateStatus.OPEN,
    )


class GlobalBudgetEstimateRule(Protocol):
    """A rule a global budget estimate must pass. Check returns its problems, or none."""

    def check(self, item: GlobalBudgetEstimate) -> list[str]: ...


@dataclass
class GlobalBudgetEstimateTitleLengthRule:
    max_length: int

    def check(self, item: GlobalBudgetEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBudgetEstimateRequiredTitleRule:
    message: str

    def check(self, item: GlobalBudgetEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBudgetEstimateAllowedColumnRule:
    allowed: list[str]

    def check(self, item: GlobalBudgetEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is duplicated"]
        return []


@dataclass
class GlobalBudgetEstimateValidator:
    """Runs every rule of a global budget estimate."""

    rules: list[GlobalBudgetEstimateRule]

    def validate(self, item: GlobalBudgetEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalBudgetEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalBudgetEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_budget_estimate_validator() -> GlobalBudgetEstimateValidator:
    return GlobalBudgetEstimateValidator(
        rules=[GlobalBudgetEstimateTitleLengthRule(max_length=255), GlobalBudgetEstimateRequiredTitleRule(message="global budget estimate needs an entry"), GlobalBudgetEstimateAllowedColumnRule(allowed=["primary", "regional"])],
    )


class GlobalBudgetEstimateStore(Protocol):
    """Keeps global budget estimates by code."""

    def find(self, code: str) -> GlobalBudgetEstimate | None: ...

    def save(self, item: GlobalBudgetEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBudgetEstimate]: ...


@dataclass
class MemoryGlobalBudgetEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBudgetEstimate]
    order: list[str]

    def find(self, code: str) -> GlobalBudgetEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBudgetEstimate) -> None:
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

    def list(self) -> list[GlobalBudgetEstimate]:
        out: list[GlobalBudgetEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_budget_estimate_store() -> GlobalBudgetEstimateStore:
    return MemoryGlobalBudgetEstimateStore(items={}, order=[])


@dataclass
class CachedGlobalBudgetEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBudgetEstimateStore
    entries: dict[str, GlobalBudgetEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBudgetEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBudgetEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBudgetEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBudgetEstimate]:
        return self.inner.list()


def new_cached_global_budget_estimate_store(
    inner: MemoryGlobalBudgetEstimateStore,
    ttl: int,
    clock: Clock,
) -> GlobalBudgetEstimateStore:
    return CachedGlobalBudgetEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalBudgetEstimateQuery:
    """Selects global budget estimates. Empty fields match all."""

    category: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBudgetEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBudgetEstimate]) -> list[GlobalBudgetEstimate]:
        matched: list[GlobalBudgetEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_budget_estimates(
    store: GlobalBudgetEstimateStore,
    query: GlobalBudgetEstimateQuery,
) -> list[GlobalBudgetEstimate]:
    return query.apply(store.list())


class GlobalBudgetEstimateModifier(Protocol):
    """One step of the global budget estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalBudgetEstimate, value: float) -> float: ...


@dataclass
class TieredGlobalBudgetEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalBudgetEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryGlobalBudgetEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: GlobalBudgetEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalBudgetEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalBudgetEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalBudgetEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalBudgetEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalBudgetEstimateEngine:
    """Runs the global budget estimate steps in order and keeps a trace of each."""

    steps: list[GlobalBudgetEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalBudgetEstimate) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalBudgetEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_budget_estimate_engine() -> GlobalBudgetEstimateEngine:
    return GlobalBudgetEstimateEngine(
        steps=[TieredGlobalBudgetEstimateAdjuster(bounds=[8325.0, 9771.0], rates=[0.95, 1.0]), CategoryGlobalBudgetEstimateAdjuster(factors={"central": 1.3}), MinimumGlobalBudgetEstimateAdjuster(minimum=20.9), CapGlobalBudgetEstimateAdjuster(cap=25116.0)],
        trace=[],
        floor=3.4,
        ceiling=48929.9,
    )


@dataclass
class GlobalBudgetEstimateReport:
    """Totals of global budget estimates by category."""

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


def build_global_budget_estimate_report(
    title: str,
    items: list[GlobalBudgetEstimate],
    clock: Clock,
) -> GlobalBudgetEstimateReport:
    groups: dict[str, list[GlobalBudgetEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalBudgetEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return GlobalBudgetEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalBudgetEstimateCoordinator:
    """Moves global budget estimates through their life cycle and keeps a journal of what it did."""

    store: GlobalBudgetEstimateStore
    validator: GlobalBudgetEstimateValidator
    clock: Clock
    journal: list[str]
    engine: GlobalBudgetEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global budget estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalBudgetEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global budget estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalBudgetEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global budget estimate {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_global_budget_estimate_coordinator(
    store: GlobalBudgetEstimateStore,
    clock: Clock,
) -> GlobalBudgetEstimateCoordinator:
    return GlobalBudgetEstimateCoordinator(
        store=store,
        validator=default_global_budget_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_global_budget_estimate_engine(),
    )


def merge_global_budget_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_budget_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def global_budget_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def global_budget_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13857.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13857.0:
            break
        spent += amount
        accepted += 1
    return accepted
