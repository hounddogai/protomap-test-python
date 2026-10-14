"""Adaptive query plan policies: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveQueryPlanPolicyStatus(StrEnum):
    """Where a adaptive query plan policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveQueryPlanPolicy:
    """A adaptive query plan policy. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    notes: str
    created_at: int
    updated_at: int
    summary: str
    quantity: int
    dataset_id: str
    status: AdaptiveQueryPlanPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQueryPlanPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQueryPlanPolicyStatus) -> bool:
        match self.status:
            case AdaptiveQueryPlanPolicyStatus.DRAFT:
                return next_ == AdaptiveQueryPlanPolicyStatus.ACTIVE
            case AdaptiveQueryPlanPolicyStatus.PENDING:
                match next_:
                    case AdaptiveQueryPlanPolicyStatus.ACTIVE:
                        return True
                return False
            case AdaptiveQueryPlanPolicyStatus.ACTIVE:
                return next_ == AdaptiveQueryPlanPolicyStatus.SUSPENDED
            case AdaptiveQueryPlanPolicyStatus.SUSPENDED:
                return next_ == AdaptiveQueryPlanPolicyStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveQueryPlanPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive query plan policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(float(self.created_at) + float(self.updated_at), 2)

    def copy(self) -> AdaptiveQueryPlanPolicy:
        return AdaptiveQueryPlanPolicy(
            code=self.code,
            name=self.name,
            cost=self.cost,
            notes=self.notes,
            created_at=self.created_at,
            updated_at=self.updated_at,
            summary=self.summary,
            quantity=self.quantity,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_query_plan_policy(code: str, name: str) -> AdaptiveQueryPlanPolicy:
    """Starts a adaptive query plan policy in status draft."""
    return AdaptiveQueryPlanPolicy(
        code=code,
        name=name,
        cost=0.0,
        notes="",
        created_at=0,
        updated_at=0,
        summary="",
        quantity=0,
        dataset_id="",
        status=AdaptiveQueryPlanPolicyStatus.DRAFT,
    )


class AdaptiveQueryPlanPolicyRule(Protocol):
    """A rule a adaptive query plan policy must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQueryPlanPolicy) -> list[str]: ...


@dataclass
class AdaptiveQueryPlanPolicyRequiredSummaryRule:
    message: str

    def check(self, item: AdaptiveQueryPlanPolicy) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQueryPlanPolicyRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveQueryPlanPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQueryPlanPolicyNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveQueryPlanPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQueryPlanPolicyCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveQueryPlanPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQueryPlanPolicyValidator:
    """Runs every rule of a adaptive query plan policy."""

    rules: list[AdaptiveQueryPlanPolicyRule]

    def validate(self, item: AdaptiveQueryPlanPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveQueryPlanPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQueryPlanPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_query_plan_policy_validator() -> AdaptiveQueryPlanPolicyValidator:
    return AdaptiveQueryPlanPolicyValidator(
        rules=[AdaptiveQueryPlanPolicyRequiredSummaryRule(message="adaptive query plan policy needs a value"), AdaptiveQueryPlanPolicyRequiredCodeRule(message="adaptive query plan policy needs a value"), AdaptiveQueryPlanPolicyNameLengthRule(max_length=3600), AdaptiveQueryPlanPolicyCodeLengthRule(max_length=120)],
    )


class AdaptiveQueryPlanPolicyStore(Protocol):
    """Keeps adaptive query plan policies by code."""

    def find(self, code: str) -> AdaptiveQueryPlanPolicy | None: ...

    def save(self, item: AdaptiveQueryPlanPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveQueryPlanPolicy]: ...


@dataclass
class MemoryAdaptiveQueryPlanPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveQueryPlanPolicy]
    order: list[str]

    def find(self, code: str) -> AdaptiveQueryPlanPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveQueryPlanPolicy) -> None:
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

    def list(self) -> list[AdaptiveQueryPlanPolicy]:
        out: list[AdaptiveQueryPlanPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_query_plan_policy_store() -> AdaptiveQueryPlanPolicyStore:
    return MemoryAdaptiveQueryPlanPolicyStore(items={}, order=[])


@dataclass
class CachedAdaptiveQueryPlanPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveQueryPlanPolicyStore
    entries: dict[str, AdaptiveQueryPlanPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveQueryPlanPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveQueryPlanPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveQueryPlanPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveQueryPlanPolicy]:
        return self.inner.list()


def new_cached_adaptive_query_plan_policy_store(
    inner: MemoryAdaptiveQueryPlanPolicyStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveQueryPlanPolicyStore:
    return CachedAdaptiveQueryPlanPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveQueryPlanPolicyQuery:
    """Selects adaptive query plan policies. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveQueryPlanPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveQueryPlanPolicy]) -> list[AdaptiveQueryPlanPolicy]:
        matched: list[AdaptiveQueryPlanPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_query_plan_policies(
    store: AdaptiveQueryPlanPolicyStore,
    query: AdaptiveQueryPlanPolicyQuery,
) -> list[AdaptiveQueryPlanPolicy]:
    return query.apply(store.list())


class AdaptiveQueryPlanPolicyFactor(Protocol):
    """One step of the adaptive query plan policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQueryPlanPolicy, value: float) -> float: ...


@dataclass
class CapAdaptiveQueryPlanPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveQueryPlanPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveQueryPlanPolicyCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: AdaptiveQueryPlanPolicy, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentAdaptiveQueryPlanPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveQueryPlanPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveQueryPlanPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveQueryPlanPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveQueryPlanPolicyEngine:
    """Runs the adaptive query plan policy steps in order and keeps a trace of each."""

    steps: list[AdaptiveQueryPlanPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveQueryPlanPolicy) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveQueryPlanPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_query_plan_policy_engine() -> AdaptiveQueryPlanPolicyEngine:
    return AdaptiveQueryPlanPolicyEngine(
        steps=[CapAdaptiveQueryPlanPolicyAdjuster(cap=37775.0), AdaptiveQueryPlanPolicyCreatedAtOffsetAdjuster(weight=1.57), PercentAdaptiveQueryPlanPolicyAdjuster(percent=4.4), MinimumAdaptiveQueryPlanPolicyAdjuster(minimum=49.0)],
        trace=[],
        floor=1.3,
        ceiling=21925.3,
    )


@dataclass
class AdaptiveQueryPlanPolicyView:
    """How screens and exports show a adaptive query plan policy."""

    code: str
    name: str
    cost: str
    notes: str
    created_at: str
    updated_at: str
    summary: str
    quantity: str
    dataset_id_text: str
    status_label: str


def to_adaptive_query_plan_policy_view(item: AdaptiveQueryPlanPolicy) -> AdaptiveQueryPlanPolicyView:
    return AdaptiveQueryPlanPolicyView(
        code=item.code,
        name=item.name,
        cost=format(item.cost, ".2f"),
        notes=item.notes,
        created_at=str(item.created_at),
        updated_at=str(item.updated_at),
        summary=item.summary,
        quantity=str(item.quantity),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_query_plan_policy_views(items: list[AdaptiveQueryPlanPolicy]) -> list[AdaptiveQueryPlanPolicyView]:
    views: list[AdaptiveQueryPlanPolicyView] = []
    for item in items:
        views.append(to_adaptive_query_plan_policy_view(item))
    return views


def sum_adaptive_query_plan_policy_view(view: AdaptiveQueryPlanPolicyView) -> float:
    parsed_cost = float(view.cost)
    parsed_created_at = int(view.created_at)
    parsed_updated_at = int(view.updated_at)
    return parsed_cost + float(parsed_created_at) + float(parsed_updated_at)


@dataclass
class AdaptiveQueryPlanPolicyReport:
    """Totals of adaptive query plan policies by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_query_plan_policy_report(
    title: str,
    items: list[AdaptiveQueryPlanPolicy],
    clock: Clock,
) -> AdaptiveQueryPlanPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveQueryPlanPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveQueryPlanPolicyManager:
    """Moves adaptive query plan policies through their life cycle and keeps a journal of what it did."""

    store: AdaptiveQueryPlanPolicyStore
    validator: AdaptiveQueryPlanPolicyValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveQueryPlanPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive query plan policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveQueryPlanPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive query plan policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveQueryPlanPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive query plan policy {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_query_plan_policy_manager(
    store: AdaptiveQueryPlanPolicyStore,
    clock: Clock,
) -> AdaptiveQueryPlanPolicyManager:
    return AdaptiveQueryPlanPolicyManager(
        store=store,
        validator=default_adaptive_query_plan_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_query_plan_policy_engine(),
    )


def classify_adaptive_query_plan_policy(score: float) -> str:
    """Names the band a adaptive query plan policy score falls in."""
    if score < 2.5:
        return "minimal"
    if score < 25.7:
        return "high"
    return "low"


def probe_adaptive_query_plan_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-query-plan-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
