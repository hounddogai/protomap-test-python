"""Query plan overrides: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_variance.dimension_window import DimensionWindow
from acme_data.domains.semantic.dimension.dimension_variance.primary_dimension_variance import (
    normalize_primary_dimension_variance_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryPlanOverrideStatus(StrEnum):
    """Where a query plan override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryPlanOverride:
    """A query plan override. Its code is unique within a tenant."""

    code: str
    label: str
    title: str
    minimum: float
    owner_team: str
    freshness_hours: int
    amount: float
    dataset_id: str
    quantity: int
    schema_version: int
    revision: int
    status: QueryPlanOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanOverrideStatus) -> bool:
        match self.status:
            case QueryPlanOverrideStatus.CREATED:
                return next_ == QueryPlanOverrideStatus.VALIDATED or next_ == QueryPlanOverrideStatus.RETIRED
            case QueryPlanOverrideStatus.VALIDATED:
                match next_:
                    case QueryPlanOverrideStatus.PUBLISHED | QueryPlanOverrideStatus.RETIRED:
                        return True
                return False
            case QueryPlanOverrideStatus.PUBLISHED:
                return next_ == QueryPlanOverrideStatus.RETIRED
        return False

    def move_to(self, next_: QueryPlanOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(self.minimum - float(self.revision), 2)

    def copy(self) -> QueryPlanOverride:
        return QueryPlanOverride(
            code=self.code,
            label=self.label,
            title=self.title,
            minimum=self.minimum,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            dataset_id=self.dataset_id,
            quantity=self.quantity,
            schema_version=self.schema_version,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_query_plan_override(code: str, label: str) -> QueryPlanOverride:
    """Starts a query plan override in status created."""
    return QueryPlanOverride(
        code=code,
        label=label,
        title="",
        minimum=0.0,
        owner_team="",
        freshness_hours=0,
        amount=0.0,
        dataset_id="",
        quantity=0,
        schema_version=0,
        revision=0,
        status=QueryPlanOverrideStatus.CREATED,
    )


class QueryPlanOverrideRule(Protocol):
    """A rule a query plan override must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanOverride) -> list[str]: ...


@dataclass
class QueryPlanOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryPlanOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class QueryPlanOverrideRequiredTitleRule:
    message: str

    def check(self, item: QueryPlanOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanOverrideAmountRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanOverride) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanOverrideFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanOverride) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanOverrideCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanOverrideValidator:
    """Runs every rule of a query plan override."""

    rules: list[QueryPlanOverrideRule]

    def validate(self, item: QueryPlanOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_override_validator() -> QueryPlanOverrideValidator:
    return QueryPlanOverrideValidator(
        rules=[QueryPlanOverrideAllowedCodeRule(allowed=[]), QueryPlanOverrideRequiredTitleRule(message="query plan override needs this field"), QueryPlanOverrideAmountRangeRule(min=4.8, max=2193.8), QueryPlanOverrideFreshnessHoursRangeRule(min=32, max=120), QueryPlanOverrideCodeLengthRule(max_length=120)],
    )


class QueryPlanOverrideStore(Protocol):
    """Keeps query plan overrides by code."""

    def find(self, code: str) -> QueryPlanOverride | None: ...

    def save(self, item: QueryPlanOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanOverride]: ...


@dataclass
class MemoryQueryPlanOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanOverride]
    order: list[str]

    def find(self, code: str) -> QueryPlanOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanOverride) -> None:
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

    def list(self) -> list[QueryPlanOverride]:
        out: list[QueryPlanOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_override_store() -> QueryPlanOverrideStore:
    return MemoryQueryPlanOverrideStore(items={}, order=[])


@dataclass
class CachedQueryPlanOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanOverrideStore
    entries: dict[str, QueryPlanOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanOverride]:
        return self.inner.list()


def new_cached_query_plan_override_store(
    inner: MemoryQueryPlanOverrideStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanOverrideStore:
    return CachedQueryPlanOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanOverrideQuery:
    """Selects query plan overrides. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanOverride) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanOverride]) -> list[QueryPlanOverride]:
        matched: list[QueryPlanOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_overrides(
    store: QueryPlanOverrideStore,
    query: QueryPlanOverrideQuery,
) -> list[QueryPlanOverride]:
    return query.apply(store.list())


def query_plan_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_query_plan_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def query_plan_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_query_plan_override(score: float) -> str:
    """Names the band a query plan override score falls in."""
    if score < 2.6:
        return "high"
    if score < 37.2:
        return "watch"
    if score < 59.0:
        return "critical"
    if score < 63.3:
        return "elevated"
    return "low"


def summarize_dimension_windows_for_override(items: list[DimensionWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_query_plan_overrides_from_window(items: list[DimensionWindow]) -> list[QueryPlanOverride]:
    out: list[QueryPlanOverride] = []
    for item in items:
        derived = new_query_plan_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_query_plan_override_extra(item: QueryPlanOverride) -> str:
    return normalize_primary_dimension_variance_code(item.code)
