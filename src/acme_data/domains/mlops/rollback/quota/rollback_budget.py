"""Rollback budgets: the record, its validation rules, stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.exception.evaluation_agreement import evaluation_agreement_weight
from acme_data.domains.mlops.evaluation.exception.evaluation_exception import EvaluationException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackBudgetStatus(StrEnum):
    """Where a rollback budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollbackBudget:
    """One rollback budget, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    limit: int
    discount: float
    null_ratio: float
    visible: bool
    status: RollbackBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollbackBudgetStatus) -> bool:
        match self.status:
            case RollbackBudgetStatus.OPEN:
                match next_:
                    case RollbackBudgetStatus.REOPENED | RollbackBudgetStatus.ARCHIVED:
                        return True
                return False
            case RollbackBudgetStatus.IN_REVIEW:
                match next_:
                    case RollbackBudgetStatus.RESOLVED | RollbackBudgetStatus.REOPENED:
                        return True
                return False
            case RollbackBudgetStatus.RESOLVED:
                return next_ == RollbackBudgetStatus.REOPENED or next_ == RollbackBudgetStatus.ARCHIVED
            case RollbackBudgetStatus.REOPENED:
                match next_:
                    case RollbackBudgetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.limit) - float(self.version), 2)

    def copy(self) -> RollbackBudget:
        return RollbackBudget(
            code=self.code,
            label=self.label,
            version=self.version,
            limit=self.limit,
            discount=self.discount,
            null_ratio=self.null_ratio,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_budget(code: str, label: str) -> RollbackBudget:
    """Starts a rollback budget in status open."""
    return RollbackBudget(
        code=code,
        label=label,
        version=0,
        limit=0,
        discount=0.0,
        null_ratio=0.0,
        visible=False,
        status=RollbackBudgetStatus.OPEN,
    )


class RollbackBudgetRule(Protocol):
    """A rule a rollback budget must pass. Check returns its problems, or none."""

    def check(self, item: RollbackBudget) -> list[str]: ...


@dataclass
class RollbackBudgetRequiredCodeRule:
    message: str

    def check(self, item: RollbackBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackBudgetNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollbackBudget) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class RollbackBudgetDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RollbackBudget) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class RollbackBudgetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RollbackBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class RollbackBudgetVisibleGuardRule:
    limit: int

    def check(self, item: RollbackBudget) -> list[str]:
        if item.visible and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollbackBudgetLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollbackBudget) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RollbackBudgetValidator:
    """Runs every rule of a rollback budget."""

    rules: list[RollbackBudgetRule]

    def validate(self, item: RollbackBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_budget_validator() -> RollbackBudgetValidator:
    return RollbackBudgetValidator(
        rules=[RollbackBudgetRequiredCodeRule(message="rollback budget needs an entry"), RollbackBudgetNullRatioRangeRule(min=7.3, max=242.5), RollbackBudgetDiscountRangeRule(min=1.9, max=4141.1), RollbackBudgetAllowedLabelRule(allowed=["batched", "primary", "lenient"]), RollbackBudgetVisibleGuardRule(limit=80), RollbackBudgetLimitRangeRule(min=255, max=255)],
    )


class RollbackBudgetStore(Protocol):
    """Keeps rollback budgets by code."""

    def find(self, code: str) -> RollbackBudget | None: ...

    def save(self, item: RollbackBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackBudget]: ...


@dataclass
class MemoryRollbackBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackBudget]
    order: list[str]

    def find(self, code: str) -> RollbackBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackBudget) -> None:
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

    def list(self) -> list[RollbackBudget]:
        out: list[RollbackBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_budget_store() -> RollbackBudgetStore:
    return MemoryRollbackBudgetStore(items={}, order=[])


@dataclass
class CachedRollbackBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackBudgetStore
    entries: dict[str, RollbackBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackBudget]:
        return self.inner.list()


def new_cached_rollback_budget_store(
    inner: MemoryRollbackBudgetStore,
    ttl: int,
    clock: Clock,
) -> RollbackBudgetStore:
    return CachedRollbackBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackBudgetQuery:
    """Selects rollback budgets. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackBudget]) -> list[RollbackBudget]:
        matched: list[RollbackBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_budgets(store: RollbackBudgetStore, query: RollbackBudgetQuery) -> list[RollbackBudget]:
    return query.apply(store.list())


@dataclass
class RollbackBudgetView:
    """How screens and exports show a rollback budget."""

    code: str
    label_text: str
    version: str
    limit_text: str
    discount: str
    null_ratio: str
    visible_text: str
    status_label: str


def to_rollback_budget_view(item: RollbackBudget) -> RollbackBudgetView:
    return RollbackBudgetView(
        code=item.code,
        label_text=item.label,
        version=str(item.version),
        limit_text=str(item.limit),
        discount=format(item.discount, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_rollback_budget_views(items: list[RollbackBudget]) -> list[RollbackBudgetView]:
    views: list[RollbackBudgetView] = []
    for item in items:
        views.append(to_rollback_budget_view(item))
    return views


def sum_rollback_budget_view(view: RollbackBudgetView) -> float:
    parsed_version = int(view.version)
    parsed_limit = int(view.limit_text)
    parsed_discount = float(view.discount)
    return float(parsed_version) + float(parsed_limit) + parsed_discount


@dataclass
class RollbackBudgetReport:
    """Totals of rollback budgets by label."""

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


def build_rollback_budget_report(title: str, items: list[RollbackBudget], clock: Clock) -> RollbackBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return RollbackBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rollback_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71095.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71095.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rollback_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_evaluation_exceptions_for_budget(items: list[EvaluationException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_rollback_budgets_from_exception(items: list[EvaluationException]) -> list[RollbackBudget]:
    out: list[RollbackBudget] = []
    for item in items:
        derived = new_rollback_budget(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_rollback_budget(item: RollbackBudget) -> float:
    return evaluation_agreement_weight(3, True)
