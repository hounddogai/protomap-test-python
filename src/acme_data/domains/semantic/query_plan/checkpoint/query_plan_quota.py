"""Query plan quotas: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QueryPlanQuotaStatus(StrEnum):
    """Where a query plan quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryPlanQuota:
    """A query plan quota as the query plan team keeps it."""

    code: str
    name: str
    feature_name: str
    dataset_id: str
    floor_value: float
    description: str
    phone: str
    status: QueryPlanQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanQuotaStatus) -> bool:
        match self.status:
            case QueryPlanQuotaStatus.REQUESTED:
                return next_ == QueryPlanQuotaStatus.EXPIRED
            case QueryPlanQuotaStatus.GRANTED:
                return next_ == QueryPlanQuotaStatus.REVOKED
            case QueryPlanQuotaStatus.REVOKED:
                return next_ == QueryPlanQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: QueryPlanQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query plan quota'} {self.code}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> QueryPlanQuota:
        return QueryPlanQuota(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            description=self.description,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_plan_quota(code: str, name: str) -> QueryPlanQuota:
    """Starts a query plan quota in status requested."""
    return QueryPlanQuota(
        code=code,
        name=name,
        feature_name="",
        dataset_id="",
        floor_value=0.0,
        description="",
        phone="",
        status=QueryPlanQuotaStatus.REQUESTED,
    )


class QueryPlanQuotaRule(Protocol):
    """A rule a query plan quota must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanQuota) -> list[str]: ...


@dataclass
class QueryPlanQuotaFeatureNameLengthRule:
    max_length: int

    def check(self, item: QueryPlanQuota) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanQuotaNameLengthRule:
    max_length: int

    def check(self, item: QueryPlanQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanQuotaRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanQuotaCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanQuotaRequiredFeatureNameRule:
    message: str

    def check(self, item: QueryPlanQuota) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanQuotaFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanQuota) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanQuotaValidator:
    """Runs every rule of a query plan quota."""

    rules: list[QueryPlanQuotaRule]

    def validate(self, item: QueryPlanQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_quota_validator() -> QueryPlanQuotaValidator:
    return QueryPlanQuotaValidator(
        rules=[QueryPlanQuotaFeatureNameLengthRule(max_length=1000), QueryPlanQuotaNameLengthRule(max_length=32), QueryPlanQuotaRequiredCodeRule(message="query plan quota needs a value"), QueryPlanQuotaCodeLengthRule(max_length=32), QueryPlanQuotaRequiredFeatureNameRule(message="query plan quota needs this field"), QueryPlanQuotaFloorValueRangeRule(min=7.5, max=2316.0)],
    )


class QueryPlanQuotaStore(Protocol):
    """Keeps query plan quotas by code."""

    def find(self, code: str) -> QueryPlanQuota | None: ...

    def save(self, item: QueryPlanQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanQuota]: ...


@dataclass
class MemoryQueryPlanQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanQuota]
    order: list[str]

    def find(self, code: str) -> QueryPlanQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanQuota) -> None:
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

    def list(self) -> list[QueryPlanQuota]:
        out: list[QueryPlanQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_quota_store() -> QueryPlanQuotaStore:
    return MemoryQueryPlanQuotaStore(items={}, order=[])


@dataclass
class CachedQueryPlanQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanQuotaStore
    entries: dict[str, QueryPlanQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanQuota]:
        return self.inner.list()


def new_cached_query_plan_quota_store(
    inner: MemoryQueryPlanQuotaStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanQuotaStore:
    return CachedQueryPlanQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanQuotaQuery:
    """Selects query plan quotas. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanQuota]) -> list[QueryPlanQuota]:
        matched: list[QueryPlanQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_quotas(store: QueryPlanQuotaStore, query: QueryPlanQuotaQuery) -> list[QueryPlanQuota]:
    return query.apply(store.list())


class QueryPlanQuotaModifier(Protocol):
    """One step of the query plan quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanQuota, value: float) -> float: ...


@dataclass
class QueryPlanQuotaFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: QueryPlanQuota, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class FlaggedQueryPlanQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryPlanQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanQuotaEngine:
    """Runs the query plan quota steps in order and keeps a trace of each."""

    steps: list[QueryPlanQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanQuota) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_quota_engine(flags: Registry) -> QueryPlanQuotaEngine:
    return QueryPlanQuotaEngine(
        steps=[QueryPlanQuotaFloorValueOffsetAdjuster(weight=1.82), FlaggedQueryPlanQuotaAdjuster(flags=flags, flag="query-plan-quota-fallback", percent=0.5), RoundingQueryPlanQuotaAdjuster(step=0.25)],
        trace=[],
        floor=3.5,
        ceiling=54749.1,
    )


@dataclass
class QueryPlanQuotaView:
    """How screens and exports show a query plan quota."""

    code: str
    name_text: str
    feature_name: str
    dataset_id: str
    floor_value: str
    description: str
    phone: str
    status_label: str


def to_query_plan_quota_view(item: QueryPlanQuota) -> QueryPlanQuotaView:
    return QueryPlanQuotaView(
        code=truncate(item.code, 80),
        name_text=truncate(item.name, 64),
        feature_name=item.feature_name,
        dataset_id=truncate(item.dataset_id, 120),
        floor_value=format(item.floor_value, ".2f"),
        description=item.description,
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_quota_views(items: list[QueryPlanQuota]) -> list[QueryPlanQuotaView]:
    views: list[QueryPlanQuotaView] = []
    for item in items:
        views.append(to_query_plan_quota_view(item))
    return views


def sum_query_plan_quota_view(view: QueryPlanQuotaView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class QueryPlanQuotaManager:
    """Moves query plan quotas through their life cycle and keeps a journal of what it did."""

    store: QueryPlanQuotaStore
    validator: QueryPlanQuotaValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan quota {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_query_plan_quota_manager(
    store: QueryPlanQuotaStore,
    clock: Clock,
    flags: Registry,
) -> QueryPlanQuotaManager:
    return QueryPlanQuotaManager(
        store=store,
        validator=default_query_plan_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_quota_engine(flags),
    )


def query_plan_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_query_plan_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_plan_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2924.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2924.0:
            break
        spent += amount
        accepted += 1
    return accepted
