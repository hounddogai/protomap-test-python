"""Fallback metric budgets: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.profile.experiment_profile import ExperimentProfile
from acme_data.domains.experimentation.experiment.profile.rolling_experiment_cycle import (
    rolling_experiment_cycle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackMetricBudgetStatus(StrEnum):
    """Where a fallback metric budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackMetricBudget:
    """The record of a fallback metric budget and its current status."""

    code: str
    title: str
    grace_days: int
    window_days: int
    limit: int
    status: FallbackMetricBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMetricBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackMetricBudgetStatus) -> bool:
        match self.status:
            case FallbackMetricBudgetStatus.DRAFT:
                return next_ == FallbackMetricBudgetStatus.ACTIVE or next_ == FallbackMetricBudgetStatus.SUSPENDED
            case FallbackMetricBudgetStatus.PENDING:
                match next_:
                    case FallbackMetricBudgetStatus.ACTIVE | FallbackMetricBudgetStatus.CLOSED:
                        return True
                return False
            case FallbackMetricBudgetStatus.ACTIVE:
                match next_:
                    case FallbackMetricBudgetStatus.SUSPENDED:
                        return True
                return False
            case FallbackMetricBudgetStatus.SUSPENDED:
                return next_ == FallbackMetricBudgetStatus.CLOSED
        return False

    def move_to(self, next_: FallbackMetricBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback metric budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.limit) * float(self.window_days), 2)

    def copy(self) -> FallbackMetricBudget:
        return FallbackMetricBudget(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            window_days=self.window_days,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_metric_budget(code: str, title: str) -> FallbackMetricBudget:
    """Starts a fallback metric budget in status draft."""
    return FallbackMetricBudget(
        code=code,
        title=title,
        grace_days=0,
        window_days=0,
        limit=0,
        status=FallbackMetricBudgetStatus.DRAFT,
    )


class FallbackMetricBudgetRule(Protocol):
    """A rule a fallback metric budget must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMetricBudget) -> list[str]: ...


@dataclass
class FallbackMetricBudgetGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMetricBudget) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMetricBudgetLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMetricBudget) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMetricBudgetWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMetricBudget) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMetricBudgetRequiredTitleRule:
    message: str

    def check(self, item: FallbackMetricBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMetricBudgetRequiredCodeRule:
    message: str

    def check(self, item: FallbackMetricBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMetricBudgetCodePrefixRule:
    prefix: str

    def check(self, item: FallbackMetricBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackMetricBudgetValidator:
    """Runs every rule of a fallback metric budget."""

    rules: list[FallbackMetricBudgetRule]

    def validate(self, item: FallbackMetricBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackMetricBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMetricBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_metric_budget_validator() -> FallbackMetricBudgetValidator:
    return FallbackMetricBudgetValidator(
        rules=[FallbackMetricBudgetGraceDaysRangeRule(min=80, max=255), FallbackMetricBudgetLimitRangeRule(min=16, max=16), FallbackMetricBudgetWindowDaysRangeRule(min=16, max=120), FallbackMetricBudgetRequiredTitleRule(message="fallback metric budget needs this field"), FallbackMetricBudgetRequiredCodeRule(message="fallback metric budget needs an entry"), FallbackMetricBudgetCodePrefixRule(prefix="X")],
    )


class FallbackMetricBudgetStore(Protocol):
    """Keeps fallback metric budgets by code."""

    def find(self, code: str) -> FallbackMetricBudget | None: ...

    def save(self, item: FallbackMetricBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMetricBudget]: ...


@dataclass
class MemoryFallbackMetricBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMetricBudget]
    order: list[str]

    def find(self, code: str) -> FallbackMetricBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMetricBudget) -> None:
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

    def list(self) -> list[FallbackMetricBudget]:
        out: list[FallbackMetricBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_metric_budget_store() -> FallbackMetricBudgetStore:
    return MemoryFallbackMetricBudgetStore(items={}, order=[])


@dataclass
class CachedFallbackMetricBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMetricBudgetStore
    entries: dict[str, FallbackMetricBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMetricBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMetricBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMetricBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMetricBudget]:
        return self.inner.list()


def new_cached_fallback_metric_budget_store(
    inner: MemoryFallbackMetricBudgetStore,
    ttl: int,
    clock: Clock,
) -> FallbackMetricBudgetStore:
    return CachedFallbackMetricBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMetricBudgetQuery:
    """Selects fallback metric budgets. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMetricBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMetricBudget]) -> list[FallbackMetricBudget]:
        matched: list[FallbackMetricBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_metric_budgets(
    store: FallbackMetricBudgetStore,
    query: FallbackMetricBudgetQuery,
) -> list[FallbackMetricBudget]:
    return query.apply(store.list())


@dataclass
class FallbackMetricBudgetView:
    """How screens and exports show a fallback metric budget."""

    code: str
    title: str
    grace_days: str
    window_days: str
    limit: str
    status_label: str


def to_fallback_metric_budget_view(item: FallbackMetricBudget) -> FallbackMetricBudgetView:
    return FallbackMetricBudgetView(
        code=truncate(item.code, 120),
        title=item.title,
        grace_days=str(item.grace_days),
        window_days=str(item.window_days),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_metric_budget_views(items: list[FallbackMetricBudget]) -> list[FallbackMetricBudgetView]:
    views: list[FallbackMetricBudgetView] = []
    for item in items:
        views.append(to_fallback_metric_budget_view(item))
    return views


def sum_fallback_metric_budget_view(view: FallbackMetricBudgetView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_window_days = int(view.window_days)
    parsed_limit = int(view.limit)
    return float(parsed_grace_days) + float(parsed_window_days) + float(parsed_limit)


@dataclass
class FallbackMetricBudgetReport:
    """Totals of fallback metric budgets by title."""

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


def build_fallback_metric_budget_report(
    title: str,
    items: list[FallbackMetricBudget],
    clock: Clock,
) -> FallbackMetricBudgetReport:
    groups: dict[str, list[FallbackMetricBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackMetricBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return FallbackMetricBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackMetricBudgetService:
    """Moves fallback metric budgets through their life cycle and keeps a journal of what it did."""

    store: FallbackMetricBudgetStore
    validator: FallbackMetricBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback metric budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMetricBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback metric budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMetricBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_fallback_metric_budget_service(
    store: FallbackMetricBudgetStore,
    clock: Clock,
) -> FallbackMetricBudgetService:
    return FallbackMetricBudgetService(
        store=store,
        validator=default_fallback_metric_budget_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_metric_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_fallback_metric_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-metric-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_metric_budget(score: float) -> str:
    """Names the band a fallback metric budget score falls in."""
    if score < 14.0:
        return "critical"
    if score < 20.7:
        return "minimal"
    if score < 37.6:
        return "watch"
    if score < 96.6:
        return "ok"
    return "high"


def fallback_metric_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_experiment_profiles_for_budget(items: list[ExperimentProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_fallback_metric_budgets_from_profile(items: list[ExperimentProfile]) -> list[FallbackMetricBudget]:
    out: list[FallbackMetricBudget] = []
    for item in items:
        derived = new_fallback_metric_budget(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_fallback_metric_budget(item: FallbackMetricBudget) -> float:
    return rolling_experiment_cycle_weight(4, True)
