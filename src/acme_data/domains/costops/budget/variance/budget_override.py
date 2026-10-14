"""Budget overrides: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.notice.query_cost_notice import (
    QueryCostNotice,
    normalize_query_cost_notice_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetOverrideStatus(StrEnum):
    """Where a budget override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BudgetOverride:
    """A budget override as the budget team keeps it."""

    code: str
    label: str
    freshness_hours: int
    summary: str
    score: float
    drift: float
    minimum: float
    ceiling: float
    category: str
    sequence: int
    name: str
    status: BudgetOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BudgetOverrideStatus) -> bool:
        match self.status:
            case BudgetOverrideStatus.PLANNED:
                return next_ == BudgetOverrideStatus.CANCELLED
            case BudgetOverrideStatus.SCHEDULED:
                match next_:
                    case BudgetOverrideStatus.IN_PROGRESS | BudgetOverrideStatus.COMPLETED:
                        return True
                return False
            case BudgetOverrideStatus.IN_PROGRESS:
                match next_:
                    case BudgetOverrideStatus.CANCELLED:
                        return True
                return False
            case BudgetOverrideStatus.COMPLETED:
                match next_:
                    case BudgetOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) + self.minimum, 2)

    def copy(self) -> BudgetOverride:
        return BudgetOverride(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            score=self.score,
            drift=self.drift,
            minimum=self.minimum,
            ceiling=self.ceiling,
            category=self.category,
            sequence=self.sequence,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_budget_override(code: str, label: str) -> BudgetOverride:
    """Starts a budget override in status planned."""
    return BudgetOverride(
        code=code,
        label=label,
        freshness_hours=0,
        summary="",
        score=0.0,
        drift=0.0,
        minimum=0.0,
        ceiling=0.0,
        category="",
        sequence=0,
        name="",
        status=BudgetOverrideStatus.PLANNED,
    )


class BudgetOverrideRule(Protocol):
    """A rule a budget override must pass. Check returns its problems, or none."""

    def check(self, item: BudgetOverride) -> list[str]: ...


@dataclass
class BudgetOverrideCodePrefixRule:
    prefix: str

    def check(self, item: BudgetOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetOverrideRequiredSummaryRule:
    message: str

    def check(self, item: BudgetOverride) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetOverrideLabelLengthRule:
    max_length: int

    def check(self, item: BudgetOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetOverrideScoreRangeRule:
    min: float
    max: float

    def check(self, item: BudgetOverride) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class BudgetOverrideAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: BudgetOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is above maximum"]
        return []


@dataclass
class BudgetOverrideCategoryLengthRule:
    max_length: int

    def check(self, item: BudgetOverride) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetOverrideValidator:
    """Runs every rule of a budget override."""

    rules: list[BudgetOverrideRule]

    def validate(self, item: BudgetOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_override_validator() -> BudgetOverrideValidator:
    return BudgetOverrideValidator(
        rules=[BudgetOverrideCodePrefixRule(prefix="REF"), BudgetOverrideRequiredSummaryRule(message="budget override needs this field"), BudgetOverrideLabelLengthRule(max_length=80), BudgetOverrideScoreRangeRule(min=6.5, max=2324.0), BudgetOverrideAllowedSummaryRule(allowed=["fallback", "scheduled", "legacy"]), BudgetOverrideCategoryLengthRule(max_length=80)],
    )


class BudgetOverrideStore(Protocol):
    """Keeps budget overrides by code."""

    def find(self, code: str) -> BudgetOverride | None: ...

    def save(self, item: BudgetOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetOverride]: ...


@dataclass
class MemoryBudgetOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetOverride]
    order: list[str]

    def find(self, code: str) -> BudgetOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetOverride) -> None:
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

    def list(self) -> list[BudgetOverride]:
        out: list[BudgetOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_override_store() -> BudgetOverrideStore:
    return MemoryBudgetOverrideStore(items={}, order=[])


@dataclass
class CachedBudgetOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetOverrideStore
    entries: dict[str, BudgetOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetOverride]:
        return self.inner.list()


def new_cached_budget_override_store(
    inner: MemoryBudgetOverrideStore,
    ttl: int,
    clock: Clock,
) -> BudgetOverrideStore:
    return CachedBudgetOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetOverrideQuery:
    """Selects budget overrides. Empty fields match all."""

    category: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetOverride]) -> list[BudgetOverride]:
        matched: list[BudgetOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_overrides(store: BudgetOverrideStore, query: BudgetOverrideQuery) -> list[BudgetOverride]:
    return query.apply(store.list())


@dataclass
class BudgetOverrideReport:
    """Totals of budget overrides by category."""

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


def build_budget_override_report(title: str, items: list[BudgetOverride], clock: Clock) -> BudgetOverrideReport:
    groups: dict[str, list[BudgetOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return BudgetOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BudgetOverrideDesk:
    """Moves budget overrides through their life cycle and keeps a journal of what it did."""

    store: BudgetOverrideStore
    validator: BudgetOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget override {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_budget_override_desk(store: BudgetOverrideStore, clock: Clock) -> BudgetOverrideDesk:
    return BudgetOverrideDesk(store=store, validator=default_budget_override_validator(), clock=clock, journal=[])


def classify_budget_override(score: float) -> str:
    """Names the band a budget override score falls in."""
    if score < 6.3:
        return "elevated"
    if score < 17.7:
        return "ok"
    if score < 35.6:
        return "high"
    if score < 90.0:
        return "medium"
    return "low"


def merge_budget_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def budget_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36666.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36666.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_budget_override_code(code: str) -> str:
    """Puts a budget override code in its canonical BO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BO-"):
        return clean
    return f"BO-{clean.replace(' ', '-')}"


def summarize_query_cost_notices_for_override(items: list[QueryCostNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_budget_overrides_from_notice(items: list[QueryCostNotice]) -> list[BudgetOverride]:
    out: list[BudgetOverride] = []
    for item in items:
        derived = new_budget_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_budget_override(item: BudgetOverride) -> str:
    return normalize_query_cost_notice_code(item.code)
