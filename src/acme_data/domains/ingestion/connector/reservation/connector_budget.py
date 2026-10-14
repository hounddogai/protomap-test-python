"""Connector budgets: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.policy.mapping_review import MappingReview
from acme_data.domains.ingestion.mapping.policy.scheduled_mapping_policy import classify_scheduled_mapping_policy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ConnectorBudgetStatus(StrEnum):
    """Where a connector budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConnectorBudget:
    """A connector budget. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    model_id: str
    dataset_id: str
    null_ratio: float
    status: ConnectorBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConnectorBudgetStatus) -> bool:
        match self.status:
            case ConnectorBudgetStatus.PLANNED:
                match next_:
                    case ConnectorBudgetStatus.SCHEDULED:
                        return True
                return False
            case ConnectorBudgetStatus.SCHEDULED:
                return next_ == ConnectorBudgetStatus.IN_PROGRESS or next_ == ConnectorBudgetStatus.CANCELLED
            case ConnectorBudgetStatus.IN_PROGRESS:
                return next_ == ConnectorBudgetStatus.CANCELLED
            case ConnectorBudgetStatus.COMPLETED:
                match next_:
                    case ConnectorBudgetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(self.null_ratio + float(self.created_at), 2)

    def copy(self) -> ConnectorBudget:
        return ConnectorBudget(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            model_id=self.model_id,
            dataset_id=self.dataset_id,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_budget(code: str, name: str) -> ConnectorBudget:
    """Starts a connector budget in status planned."""
    return ConnectorBudget(
        code=code,
        name=name,
        created_at=0,
        model_id="",
        dataset_id="",
        null_ratio=0.0,
        status=ConnectorBudgetStatus.PLANNED,
    )


class ConnectorBudgetRule(Protocol):
    """A rule a connector budget must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorBudget) -> list[str]: ...


@dataclass
class ConnectorBudgetNameLengthRule:
    max_length: int

    def check(self, item: ConnectorBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorBudgetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorBudget) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ConnectorBudgetModelIdLengthRule:
    max_length: int

    def check(self, item: ConnectorBudget) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorBudgetRequiredCodeRule:
    message: str

    def check(self, item: ConnectorBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorBudgetValidator:
    """Runs every rule of a connector budget."""

    rules: list[ConnectorBudgetRule]

    def validate(self, item: ConnectorBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_budget_validator() -> ConnectorBudgetValidator:
    return ConnectorBudgetValidator(
        rules=[ConnectorBudgetNameLengthRule(max_length=80), ConnectorBudgetCreatedAtRangeRule(min=16, max=80), ConnectorBudgetModelIdLengthRule(max_length=255), ConnectorBudgetRequiredCodeRule(message="connector budget needs an entry")],
    )


class ConnectorBudgetStore(Protocol):
    """Keeps connector budgets by code."""

    def find(self, code: str) -> ConnectorBudget | None: ...

    def save(self, item: ConnectorBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorBudget]: ...


@dataclass
class MemoryConnectorBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorBudget]
    order: list[str]

    def find(self, code: str) -> ConnectorBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorBudget) -> None:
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

    def list(self) -> list[ConnectorBudget]:
        out: list[ConnectorBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_budget_store() -> ConnectorBudgetStore:
    return MemoryConnectorBudgetStore(items={}, order=[])


@dataclass
class CachedConnectorBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorBudgetStore
    entries: dict[str, ConnectorBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorBudget]:
        return self.inner.list()


def new_cached_connector_budget_store(
    inner: MemoryConnectorBudgetStore,
    ttl: int,
    clock: Clock,
) -> ConnectorBudgetStore:
    return CachedConnectorBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorBudgetQuery:
    """Selects connector budgets. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorBudget]) -> list[ConnectorBudget]:
        matched: list[ConnectorBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_budgets(store: ConnectorBudgetStore, query: ConnectorBudgetQuery) -> list[ConnectorBudget]:
    return query.apply(store.list())


@dataclass
class ConnectorBudgetView:
    """How screens and exports show a connector budget."""

    code: str
    name: str
    created_at: str
    model_id: str
    dataset_id_text: str
    null_ratio_text: str
    status_label: str


def to_connector_budget_view(item: ConnectorBudget) -> ConnectorBudgetView:
    return ConnectorBudgetView(
        code=truncate(item.code, 40),
        name=item.name,
        created_at=str(item.created_at),
        model_id=truncate(item.model_id, 80),
        dataset_id_text=truncate(item.dataset_id, 64),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_connector_budget_views(items: list[ConnectorBudget]) -> list[ConnectorBudgetView]:
    views: list[ConnectorBudgetView] = []
    for item in items:
        views.append(to_connector_budget_view(item))
    return views


def sum_connector_budget_view(view: ConnectorBudgetView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_created_at) + parsed_null_ratio


def classify_connector_budget(score: float) -> str:
    """Names the band a connector budget score falls in."""
    if score < 4.6:
        return "medium"
    if score < 5.7:
        return "elevated"
    return "ok"


def connector_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_connector_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_mapping_reviews_for_budget(items: list[MappingReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_connector_budgets_from_review(items: list[MappingReview]) -> list[ConnectorBudget]:
    out: list[ConnectorBudget] = []
    for item in items:
        derived = new_connector_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_connector_budget(item: ConnectorBudget) -> str:
    return classify_scheduled_mapping_policy(item.weighted_value())
