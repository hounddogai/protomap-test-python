"""Global budget exceptions: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.claim.idle_cluster_claim import IdleClusterClaim
from acme_data.domains.costops.idle_cluster.claim.rolling_idle_cluster_score import (
    normalize_rolling_idle_cluster_score_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalBudgetExceptionStatus(StrEnum):
    """Where a global budget exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalBudgetException:
    """One global budget exception, with what the planners need to act on it."""

    code: str
    label: str
    sequence: int
    reviewer: str
    feature_name: str
    region: str
    status: GlobalBudgetExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBudgetExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalBudgetExceptionStatus) -> bool:
        match self.status:
            case GlobalBudgetExceptionStatus.PLANNED:
                return next_ == GlobalBudgetExceptionStatus.SCHEDULED or next_ == GlobalBudgetExceptionStatus.CANCELLED
            case GlobalBudgetExceptionStatus.SCHEDULED:
                match next_:
                    case GlobalBudgetExceptionStatus.COMPLETED:
                        return True
                return False
            case GlobalBudgetExceptionStatus.IN_PROGRESS:
                return next_ == GlobalBudgetExceptionStatus.COMPLETED
            case GlobalBudgetExceptionStatus.COMPLETED:
                match next_:
                    case GlobalBudgetExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalBudgetExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global budget exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> GlobalBudgetException:
        return GlobalBudgetException(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            reviewer=self.reviewer,
            feature_name=self.feature_name,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_budget_exception(code: str, label: str) -> GlobalBudgetException:
    """Starts a global budget exception in status planned."""
    return GlobalBudgetException(
        code=code,
        label=label,
        sequence=0,
        reviewer="",
        feature_name="",
        region="",
        status=GlobalBudgetExceptionStatus.PLANNED,
    )


class GlobalBudgetExceptionRule(Protocol):
    """A rule a global budget exception must pass. Check returns its problems, or none."""

    def check(self, item: GlobalBudgetException) -> list[str]: ...


@dataclass
class GlobalBudgetExceptionCodePrefixRule:
    prefix: str

    def check(self, item: GlobalBudgetException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalBudgetExceptionRequiredFeatureNameRule:
    message: str

    def check(self, item: GlobalBudgetException) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBudgetExceptionAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: GlobalBudgetException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is stale"]
        return []


@dataclass
class GlobalBudgetExceptionValidator:
    """Runs every rule of a global budget exception."""

    rules: list[GlobalBudgetExceptionRule]

    def validate(self, item: GlobalBudgetException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalBudgetException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalBudgetException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_budget_exception_validator() -> GlobalBudgetExceptionValidator:
    return GlobalBudgetExceptionValidator(
        rules=[GlobalBudgetExceptionCodePrefixRule(prefix="OPS"), GlobalBudgetExceptionRequiredFeatureNameRule(message="global budget exception needs this field"), GlobalBudgetExceptionAllowedReviewerRule(allowed=["lenient", "scheduled", "seasonal"])],
    )


class GlobalBudgetExceptionStore(Protocol):
    """Keeps global budget exceptions by code."""

    def find(self, code: str) -> GlobalBudgetException | None: ...

    def save(self, item: GlobalBudgetException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBudgetException]: ...


@dataclass
class MemoryGlobalBudgetExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBudgetException]
    order: list[str]

    def find(self, code: str) -> GlobalBudgetException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBudgetException) -> None:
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

    def list(self) -> list[GlobalBudgetException]:
        out: list[GlobalBudgetException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_budget_exception_store() -> GlobalBudgetExceptionStore:
    return MemoryGlobalBudgetExceptionStore(items={}, order=[])


@dataclass
class CachedGlobalBudgetExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBudgetExceptionStore
    entries: dict[str, GlobalBudgetException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBudgetException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBudgetException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBudgetException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBudgetException]:
        return self.inner.list()


def new_cached_global_budget_exception_store(
    inner: MemoryGlobalBudgetExceptionStore,
    ttl: int,
    clock: Clock,
) -> GlobalBudgetExceptionStore:
    return CachedGlobalBudgetExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalBudgetExceptionQuery:
    """Selects global budget exceptions. Empty fields match all."""

    region: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBudgetException) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBudgetException]) -> list[GlobalBudgetException]:
        matched: list[GlobalBudgetException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_budget_exceptions(
    store: GlobalBudgetExceptionStore,
    query: GlobalBudgetExceptionQuery,
) -> list[GlobalBudgetException]:
    return query.apply(store.list())


@dataclass
class GlobalBudgetExceptionReport:
    """Totals of global budget exceptions by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_global_budget_exception_report(
    title: str,
    items: list[GlobalBudgetException],
    clock: Clock,
) -> GlobalBudgetExceptionReport:
    groups: dict[str, list[GlobalBudgetException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalBudgetException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GlobalBudgetExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_budget_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_budget_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_budget_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32203.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32203.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_budget_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-budget-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_idle_cluster_claims_for_exception(items: list[IdleClusterClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_global_budget_exceptions_from_claim(items: list[IdleClusterClaim]) -> list[GlobalBudgetException]:
    out: list[GlobalBudgetException] = []
    for item in items:
        derived = new_global_budget_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_global_budget_exception(item: GlobalBudgetException) -> str:
    return normalize_rolling_idle_cluster_score_code(item.code)
