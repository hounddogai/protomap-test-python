"""Query plan policies: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.cycle.view_cycle import view_cycle_weight
from acme_data.domains.semantic.view.cycle.view_reservation import ViewReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class QueryPlanPolicyStatus(StrEnum):
    """Where a query plan policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryPlanPolicy:
    """The record of a query plan policy and its current status."""

    code: str
    label: str
    reviewer: str
    category: str
    bytes_scanned: int
    timezone: str
    source: str
    ends_at: int
    status: QueryPlanPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanPolicyStatus) -> bool:
        match self.status:
            case QueryPlanPolicyStatus.PLANNED:
                match next_:
                    case QueryPlanPolicyStatus.SCHEDULED | QueryPlanPolicyStatus.CANCELLED:
                        return True
                return False
            case QueryPlanPolicyStatus.SCHEDULED:
                match next_:
                    case QueryPlanPolicyStatus.IN_PROGRESS | QueryPlanPolicyStatus.COMPLETED:
                        return True
                return False
            case QueryPlanPolicyStatus.IN_PROGRESS:
                match next_:
                    case QueryPlanPolicyStatus.CANCELLED:
                        return True
                return False
            case QueryPlanPolicyStatus.COMPLETED:
                return next_ == QueryPlanPolicyStatus.CANCELLED
        return False

    def move_to(self, next_: QueryPlanPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'query plan policy'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.bytes_scanned) + float(self.ends_at), 2)

    def copy(self) -> QueryPlanPolicy:
        return QueryPlanPolicy(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            category=self.category,
            bytes_scanned=self.bytes_scanned,
            timezone=self.timezone,
            source=self.source,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_query_plan_policy(code: str, label: str) -> QueryPlanPolicy:
    """Starts a query plan policy in status planned."""
    return QueryPlanPolicy(
        code=code,
        label=label,
        reviewer="",
        category="",
        bytes_scanned=0,
        timezone="",
        source="",
        ends_at=0,
        status=QueryPlanPolicyStatus.PLANNED,
    )


class QueryPlanPolicyRule(Protocol):
    """A rule a query plan policy must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanPolicy) -> list[str]: ...


@dataclass
class QueryPlanPolicyBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanPolicy) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanPolicyCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanPolicyAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: QueryPlanPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is missing"]
        return []


@dataclass
class QueryPlanPolicyCategoryLengthRule:
    max_length: int

    def check(self, item: QueryPlanPolicy) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanPolicyRequiredLabelRule:
    message: str

    def check(self, item: QueryPlanPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanPolicyValidator:
    """Runs every rule of a query plan policy."""

    rules: list[QueryPlanPolicyRule]

    def validate(self, item: QueryPlanPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_policy_validator() -> QueryPlanPolicyValidator:
    return QueryPlanPolicyValidator(
        rules=[QueryPlanPolicyBytesScannedRangeRule(min=80, max=255), QueryPlanPolicyCodePrefixRule(prefix="ACM"), QueryPlanPolicyAllowedTimezoneRule(allowed=["batched", "fallback", "fallback"]), QueryPlanPolicyCategoryLengthRule(max_length=32), QueryPlanPolicyRequiredLabelRule(message="query plan policy needs a value")],
    )


class QueryPlanPolicyStore(Protocol):
    """Keeps query plan policies by code."""

    def find(self, code: str) -> QueryPlanPolicy | None: ...

    def save(self, item: QueryPlanPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanPolicy]: ...


@dataclass
class MemoryQueryPlanPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanPolicy]
    order: list[str]

    def find(self, code: str) -> QueryPlanPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanPolicy) -> None:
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

    def list(self) -> list[QueryPlanPolicy]:
        out: list[QueryPlanPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_policy_store() -> QueryPlanPolicyStore:
    return MemoryQueryPlanPolicyStore(items={}, order=[])


@dataclass
class CachedQueryPlanPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanPolicyStore
    entries: dict[str, QueryPlanPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanPolicy]:
        return self.inner.list()


def new_cached_query_plan_policy_store(
    inner: MemoryQueryPlanPolicyStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanPolicyStore:
    return CachedQueryPlanPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanPolicyQuery:
    """Selects query plan policies. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanPolicy]) -> list[QueryPlanPolicy]:
        matched: list[QueryPlanPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_policies(store: QueryPlanPolicyStore, query: QueryPlanPolicyQuery) -> list[QueryPlanPolicy]:
    return query.apply(store.list())


class QueryPlanPolicyStep(Protocol):
    """One step of the query plan policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanPolicy, value: float) -> float: ...


@dataclass
class PercentQueryPlanPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryQueryPlanPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: QueryPlanPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQueryPlanPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryPlanPolicyBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: QueryPlanPolicy, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapQueryPlanPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedQueryPlanPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryPlanPolicyEngine:
    """Runs the query plan policy steps in order and keeps a trace of each."""

    steps: list[QueryPlanPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanPolicy) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_policy_engine(flags: Registry) -> QueryPlanPolicyEngine:
    return QueryPlanPolicyEngine(
        steps=[PercentQueryPlanPolicyAdjuster(percent=18.8), CategoryQueryPlanPolicyAdjuster(factors={"south": 0.85, "online": 0.98, "north": 1.21}), TieredQueryPlanPolicyAdjuster(bounds=[360.0, 8935.0], rates=[1.09, 0.84]), QueryPlanPolicyBytesScannedOffsetAdjuster(weight=1.77), CapQueryPlanPolicyAdjuster(cap=14362.0), FlaggedQueryPlanPolicyAdjuster(flags=flags, flag="query-plan-policy-batched", percent=-1.0)],
        trace=[],
        floor=3.2,
        ceiling=89596.3,
    )


@dataclass
class QueryPlanPolicyView:
    """How screens and exports show a query plan policy."""

    code_text: str
    label: str
    reviewer_text: str
    category: str
    bytes_scanned: str
    timezone_text: str
    source_text: str
    ends_at: str
    status_label: str


def to_query_plan_policy_view(item: QueryPlanPolicy) -> QueryPlanPolicyView:
    return QueryPlanPolicyView(
        code_text=item.code,
        label=item.label,
        reviewer_text=item.reviewer,
        category=truncate(item.category, 64),
        bytes_scanned=str(item.bytes_scanned),
        timezone_text=truncate(item.timezone, 120),
        source_text=item.source,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_policy_views(items: list[QueryPlanPolicy]) -> list[QueryPlanPolicyView]:
    views: list[QueryPlanPolicyView] = []
    for item in items:
        views.append(to_query_plan_policy_view(item))
    return views


def sum_query_plan_policy_view(view: QueryPlanPolicyView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_bytes_scanned) + float(parsed_ends_at)


def classify_query_plan_policy(score: float) -> str:
    """Names the band a query plan policy score falls in."""
    if score < 28.2:
        return "ok"
    if score < 59.0:
        return "critical"
    return "minimal"


def query_plan_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def query_plan_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33699.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33699.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_query_plan_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_view_reservations_for_policy(items: list[ViewReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_query_plan_policies_from_reservation(items: list[ViewReservation]) -> list[QueryPlanPolicy]:
    out: list[QueryPlanPolicy] = []
    for item in items:
        derived = new_query_plan_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_query_plan_policy(item: QueryPlanPolicy) -> float:
    return view_cycle_weight(8, True)
