"""Global schedule plans: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalSchedulePlanStatus(StrEnum):
    """Where a global schedule plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalSchedulePlan:
    """A global schedule plan. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    duration_minutes: int
    sample_rate: float
    attributes: dict[str, str]
    feature_name: str
    cost: float
    status: GlobalSchedulePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSchedulePlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalSchedulePlanStatus) -> bool:
        match self.status:
            case GlobalSchedulePlanStatus.PROPOSED:
                return next_ == GlobalSchedulePlanStatus.REJECTED or next_ == GlobalSchedulePlanStatus.WITHDRAWN
            case GlobalSchedulePlanStatus.APPROVED:
                return next_ == GlobalSchedulePlanStatus.REJECTED or next_ == GlobalSchedulePlanStatus.WITHDRAWN
            case GlobalSchedulePlanStatus.REJECTED:
                return next_ == GlobalSchedulePlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalSchedulePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schedule plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.cost + float(self.duration_minutes), 2)

    def copy(self) -> GlobalSchedulePlan:
        return GlobalSchedulePlan(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            attributes=self.attributes,
            feature_name=self.feature_name,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_schedule_plan(code: str, name: str) -> GlobalSchedulePlan:
    """Starts a global schedule plan in status proposed."""
    return GlobalSchedulePlan(
        code=code,
        name=name,
        schema_version=0,
        duration_minutes=0,
        sample_rate=0.0,
        attributes={},
        feature_name="",
        cost=0.0,
        status=GlobalSchedulePlanStatus.PROPOSED,
    )


class GlobalSchedulePlanRule(Protocol):
    """A rule a global schedule plan must pass. Check returns its problems, or none."""

    def check(self, item: GlobalSchedulePlan) -> list[str]: ...


@dataclass
class GlobalSchedulePlanFeatureNameLengthRule:
    max_length: int

    def check(self, item: GlobalSchedulePlan) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalSchedulePlanRequiredFeatureNameRule:
    message: str

    def check(self, item: GlobalSchedulePlan) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSchedulePlanRequiredCodeRule:
    message: str

    def check(self, item: GlobalSchedulePlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSchedulePlanCostRangeRule:
    min: float
    max: float

    def check(self, item: GlobalSchedulePlan) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalSchedulePlanSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalSchedulePlan) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalSchedulePlanDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GlobalSchedulePlan) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class GlobalSchedulePlanValidator:
    """Runs every rule of a global schedule plan."""

    rules: list[GlobalSchedulePlanRule]

    def validate(self, item: GlobalSchedulePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalSchedulePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalSchedulePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_schedule_plan_validator() -> GlobalSchedulePlanValidator:
    return GlobalSchedulePlanValidator(
        rules=[GlobalSchedulePlanFeatureNameLengthRule(max_length=32), GlobalSchedulePlanRequiredFeatureNameRule(message="global schedule plan needs an entry"), GlobalSchedulePlanRequiredCodeRule(message="global schedule plan needs an entry"), GlobalSchedulePlanCostRangeRule(min=5.1, max=3707.3), GlobalSchedulePlanSampleRateRangeRule(min=8.1, max=2516.9), GlobalSchedulePlanDurationMinutesRangeRule(min=16, max=1000)],
    )


class GlobalSchedulePlanStore(Protocol):
    """Keeps global schedule plans by code."""

    def find(self, code: str) -> GlobalSchedulePlan | None: ...

    def save(self, item: GlobalSchedulePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalSchedulePlan]: ...


@dataclass
class MemoryGlobalSchedulePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalSchedulePlan]
    order: list[str]

    def find(self, code: str) -> GlobalSchedulePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalSchedulePlan) -> None:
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

    def list(self) -> list[GlobalSchedulePlan]:
        out: list[GlobalSchedulePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schedule_plan_store() -> GlobalSchedulePlanStore:
    return MemoryGlobalSchedulePlanStore(items={}, order=[])


@dataclass
class CachedGlobalSchedulePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalSchedulePlanStore
    entries: dict[str, GlobalSchedulePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalSchedulePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalSchedulePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalSchedulePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalSchedulePlan]:
        return self.inner.list()


def new_cached_global_schedule_plan_store(
    inner: MemoryGlobalSchedulePlanStore,
    ttl: int,
    clock: Clock,
) -> GlobalSchedulePlanStore:
    return CachedGlobalSchedulePlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalSchedulePlanQuery:
    """Selects global schedule plans. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalSchedulePlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalSchedulePlan]) -> list[GlobalSchedulePlan]:
        matched: list[GlobalSchedulePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schedule_plans(
    store: GlobalSchedulePlanStore,
    query: GlobalSchedulePlanQuery,
) -> list[GlobalSchedulePlan]:
    return query.apply(store.list())


def global_schedule_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_global_schedule_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-schedule-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
