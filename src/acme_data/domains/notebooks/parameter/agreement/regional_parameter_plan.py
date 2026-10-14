"""Regional parameter plans: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalParameterPlanStatus(StrEnum):
    """Where a regional parameter plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalParameterPlan:
    """One regional parameter plan, with what the planners need to act on it."""

    code: str
    label: str
    discount: float
    schema_version: int
    active: bool
    maximum: float
    created_at: int
    quantity: int
    status: RegionalParameterPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterPlanStatus) -> bool:
        match self.status:
            case RegionalParameterPlanStatus.CREATED:
                match next_:
                    case RegionalParameterPlanStatus.VALIDATED | RegionalParameterPlanStatus.RETIRED:
                        return True
                return False
            case RegionalParameterPlanStatus.VALIDATED:
                match next_:
                    case RegionalParameterPlanStatus.PUBLISHED:
                        return True
                return False
            case RegionalParameterPlanStatus.PUBLISHED:
                match next_:
                    case RegionalParameterPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalParameterPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(float(self.quantity) + float(self.schema_version), 2)

    def copy(self) -> RegionalParameterPlan:
        return RegionalParameterPlan(
            code=self.code,
            label=self.label,
            discount=self.discount,
            schema_version=self.schema_version,
            active=self.active,
            maximum=self.maximum,
            created_at=self.created_at,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_parameter_plan(code: str, label: str) -> RegionalParameterPlan:
    """Starts a regional parameter plan in status created."""
    return RegionalParameterPlan(
        code=code,
        label=label,
        discount=0.0,
        schema_version=0,
        active=False,
        maximum=0.0,
        created_at=0,
        quantity=0,
        status=RegionalParameterPlanStatus.CREATED,
    )


class RegionalParameterPlanRule(Protocol):
    """A rule a regional parameter plan must pass. Check returns its problems, or none."""

    def check(self, item: RegionalParameterPlan) -> list[str]: ...


@dataclass
class RegionalParameterPlanDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalParameterPlan) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class RegionalParameterPlanSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalParameterPlan) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class RegionalParameterPlanCodePrefixRule:
    prefix: str

    def check(self, item: RegionalParameterPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalParameterPlanValidator:
    """Runs every rule of a regional parameter plan."""

    rules: list[RegionalParameterPlanRule]

    def validate(self, item: RegionalParameterPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalParameterPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalParameterPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_parameter_plan_validator() -> RegionalParameterPlanValidator:
    return RegionalParameterPlanValidator(
        rules=[RegionalParameterPlanDiscountRangeRule(min=6.9, max=4270.6), RegionalParameterPlanSchemaVersionRangeRule(min=120, max=3600), RegionalParameterPlanCodePrefixRule(prefix="X")],
    )


class RegionalParameterPlanStore(Protocol):
    """Keeps regional parameter plans by code."""

    def find(self, code: str) -> RegionalParameterPlan | None: ...

    def save(self, item: RegionalParameterPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalParameterPlan]: ...


@dataclass
class MemoryRegionalParameterPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalParameterPlan]
    order: list[str]

    def find(self, code: str) -> RegionalParameterPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalParameterPlan) -> None:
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

    def list(self) -> list[RegionalParameterPlan]:
        out: list[RegionalParameterPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_parameter_plan_store() -> RegionalParameterPlanStore:
    return MemoryRegionalParameterPlanStore(items={}, order=[])


@dataclass
class CachedRegionalParameterPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalParameterPlanStore
    entries: dict[str, RegionalParameterPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalParameterPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalParameterPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalParameterPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalParameterPlan]:
        return self.inner.list()


def new_cached_regional_parameter_plan_store(
    inner: MemoryRegionalParameterPlanStore,
    ttl: int,
    clock: Clock,
) -> RegionalParameterPlanStore:
    return CachedRegionalParameterPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalParameterPlanQuery:
    """Selects regional parameter plans. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalParameterPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalParameterPlan]) -> list[RegionalParameterPlan]:
        matched: list[RegionalParameterPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_parameter_plans(
    store: RegionalParameterPlanStore,
    query: RegionalParameterPlanQuery,
) -> list[RegionalParameterPlan]:
    return query.apply(store.list())


def regional_parameter_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4239.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4239.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_parameter_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-parameter-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_parameter_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_regional_parameter_plan(score: float) -> str:
    """Names the band a regional parameter plan score falls in."""
    if score < 1.7:
        return "watch"
    if score < 21.3:
        return "ok"
    if score < 34.1:
        return "elevated"
    return "high"
