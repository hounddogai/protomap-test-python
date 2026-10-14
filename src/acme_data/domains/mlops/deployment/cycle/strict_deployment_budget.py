"""Strict deployment budgets: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.baseline.deployment_baseline import normalize_deployment_baseline_code
from acme_data.domains.mlops.deployment.baseline.deployment_rule import DeploymentRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictDeploymentBudgetStatus(StrEnum):
    """Where a strict deployment budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictDeploymentBudget:
    """A strict deployment budget. Its code is unique within a tenant."""

    code: str
    label: str
    null_ratio: float
    archived: bool
    drift: float
    ends_at: int
    status: StrictDeploymentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeploymentBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictDeploymentBudgetStatus) -> bool:
        match self.status:
            case StrictDeploymentBudgetStatus.PLANNED:
                match next_:
                    case StrictDeploymentBudgetStatus.SCHEDULED:
                        return True
                return False
            case StrictDeploymentBudgetStatus.SCHEDULED:
                match next_:
                    case StrictDeploymentBudgetStatus.IN_PROGRESS | StrictDeploymentBudgetStatus.CANCELLED:
                        return True
                return False
            case StrictDeploymentBudgetStatus.IN_PROGRESS:
                match next_:
                    case StrictDeploymentBudgetStatus.COMPLETED:
                        return True
                return False
            case StrictDeploymentBudgetStatus.COMPLETED:
                return next_ == StrictDeploymentBudgetStatus.CANCELLED
        return False

    def move_to(self, next_: StrictDeploymentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict deployment budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.ends_at) - self.null_ratio, 2)

    def copy(self) -> StrictDeploymentBudget:
        return StrictDeploymentBudget(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            archived=self.archived,
            drift=self.drift,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_deployment_budget(code: str, label: str) -> StrictDeploymentBudget:
    """Starts a strict deployment budget in status planned."""
    return StrictDeploymentBudget(
        code=code,
        label=label,
        null_ratio=0.0,
        archived=False,
        drift=0.0,
        ends_at=0,
        status=StrictDeploymentBudgetStatus.PLANNED,
    )


class StrictDeploymentBudgetRule(Protocol):
    """A rule a strict deployment budget must pass. Check returns its problems, or none."""

    def check(self, item: StrictDeploymentBudget) -> list[str]: ...


@dataclass
class StrictDeploymentBudgetCodeLengthRule:
    max_length: int

    def check(self, item: StrictDeploymentBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeploymentBudgetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictDeploymentBudget) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictDeploymentBudgetArchivedGuardRule:
    limit: float

    def check(self, item: StrictDeploymentBudget) -> list[str]:
        if item.archived and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while archived"]
        return []


@dataclass
class StrictDeploymentBudgetValidator:
    """Runs every rule of a strict deployment budget."""

    rules: list[StrictDeploymentBudgetRule]

    def validate(self, item: StrictDeploymentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictDeploymentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDeploymentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_deployment_budget_validator() -> StrictDeploymentBudgetValidator:
    return StrictDeploymentBudgetValidator(
        rules=[StrictDeploymentBudgetCodeLengthRule(max_length=86400), StrictDeploymentBudgetEndsAtRangeRule(min=80, max=80), StrictDeploymentBudgetArchivedGuardRule(limit=9.2)],
    )


class StrictDeploymentBudgetStore(Protocol):
    """Keeps strict deployment budgets by code."""

    def find(self, code: str) -> StrictDeploymentBudget | None: ...

    def save(self, item: StrictDeploymentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDeploymentBudget]: ...


@dataclass
class MemoryStrictDeploymentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDeploymentBudget]
    order: list[str]

    def find(self, code: str) -> StrictDeploymentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDeploymentBudget) -> None:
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

    def list(self) -> list[StrictDeploymentBudget]:
        out: list[StrictDeploymentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_deployment_budget_store() -> StrictDeploymentBudgetStore:
    return MemoryStrictDeploymentBudgetStore(items={}, order=[])


@dataclass
class CachedStrictDeploymentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDeploymentBudgetStore
    entries: dict[str, StrictDeploymentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDeploymentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDeploymentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDeploymentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDeploymentBudget]:
        return self.inner.list()


def new_cached_strict_deployment_budget_store(
    inner: MemoryStrictDeploymentBudgetStore,
    ttl: int,
    clock: Clock,
) -> StrictDeploymentBudgetStore:
    return CachedStrictDeploymentBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDeploymentBudgetQuery:
    """Selects strict deployment budgets. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDeploymentBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDeploymentBudget]) -> list[StrictDeploymentBudget]:
        matched: list[StrictDeploymentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_deployment_budgets(
    store: StrictDeploymentBudgetStore,
    query: StrictDeploymentBudgetQuery,
) -> list[StrictDeploymentBudget]:
    return query.apply(store.list())


@dataclass
class StrictDeploymentBudgetView:
    """How screens and exports show a strict deployment budget."""

    code: str
    label_text: str
    null_ratio: str
    archived: str
    drift_text: str
    ends_at_text: str
    status_label: str


def to_strict_deployment_budget_view(item: StrictDeploymentBudget) -> StrictDeploymentBudgetView:
    return StrictDeploymentBudgetView(
        code=truncate(item.code, 64),
        label_text=item.label,
        null_ratio=format(item.null_ratio, ".2f"),
        archived=f"{item.archived}",
        drift_text=format(item.drift, ".2f"),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_deployment_budget_views(items: list[StrictDeploymentBudget]) -> list[StrictDeploymentBudgetView]:
    views: list[StrictDeploymentBudgetView] = []
    for item in items:
        views.append(to_strict_deployment_budget_view(item))
    return views


def sum_strict_deployment_budget_view(view: StrictDeploymentBudgetView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_drift = float(view.drift_text)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_null_ratio + parsed_drift + float(parsed_ends_at)


@dataclass
class StrictDeploymentBudgetWorkflow:
    """Moves strict deployment budgets through their life cycle and keeps a journal of what it did."""

    store: StrictDeploymentBudgetStore
    validator: StrictDeploymentBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict deployment budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictDeploymentBudgetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict deployment budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictDeploymentBudgetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_deployment_budget_workflow(
    store: StrictDeploymentBudgetStore,
    clock: Clock,
) -> StrictDeploymentBudgetWorkflow:
    return StrictDeploymentBudgetWorkflow(
        store=store,
        validator=default_strict_deployment_budget_validator(),
        clock=clock,
        journal=[],
    )


def classify_strict_deployment_budget(score: float) -> str:
    """Names the band a strict deployment budget score falls in."""
    if score < 7.7:
        return "watch"
    if score < 93.4:
        return "medium"
    return "ok"


def normalize_strict_deployment_budget_code(code: str) -> str:
    """Puts a strict deployment budget code in its canonical SDB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDB-"):
        return clean
    return f"SDB-{clean.replace(' ', '-')}"


def probe_strict_deployment_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-deployment-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_strict_deployment_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_deployment_rules_for_budget(items: list[DeploymentRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_strict_deployment_budgets_from_rule(items: list[DeploymentRule]) -> list[StrictDeploymentBudget]:
    out: list[StrictDeploymentBudget] = []
    for item in items:
        derived = new_strict_deployment_budget(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_strict_deployment_budget(item: StrictDeploymentBudget) -> str:
    return normalize_deployment_baseline_code(item.code)
