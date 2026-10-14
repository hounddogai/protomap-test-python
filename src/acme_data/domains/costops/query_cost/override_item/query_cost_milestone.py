"""Query cost milestones: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.threshold.storage_tier_target import StorageTierTarget
from acme_data.domains.costops.storage_tier.threshold.storage_tier_threshold import classify_storage_tier_threshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostMilestoneStatus(StrEnum):
    """Where a query cost milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostMilestone:
    """A query cost milestone as the query cost team keeps it."""

    code: str
    name: str
    notes: str
    partition: str
    summary: str
    retries: int
    status: QueryCostMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostMilestoneStatus) -> bool:
        match self.status:
            case QueryCostMilestoneStatus.DRAFT:
                return next_ == QueryCostMilestoneStatus.PENDING or next_ == QueryCostMilestoneStatus.CLOSED
            case QueryCostMilestoneStatus.PENDING:
                return next_ == QueryCostMilestoneStatus.ACTIVE
            case QueryCostMilestoneStatus.ACTIVE:
                match next_:
                    case QueryCostMilestoneStatus.SUSPENDED:
                        return True
                return False
            case QueryCostMilestoneStatus.SUSPENDED:
                return next_ == QueryCostMilestoneStatus.CLOSED
        return False

    def move_to(self, next_: QueryCostMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query cost milestone'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> QueryCostMilestone:
        return QueryCostMilestone(
            code=self.code,
            name=self.name,
            notes=self.notes,
            partition=self.partition,
            summary=self.summary,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_cost_milestone(code: str, name: str) -> QueryCostMilestone:
    """Starts a query cost milestone in status draft."""
    return QueryCostMilestone(
        code=code,
        name=name,
        notes="",
        partition="",
        summary="",
        retries=0,
        status=QueryCostMilestoneStatus.DRAFT,
    )


class QueryCostMilestoneRule(Protocol):
    """A rule a query cost milestone must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostMilestone) -> list[str]: ...


@dataclass
class QueryCostMilestonePartitionLengthRule:
    max_length: int

    def check(self, item: QueryCostMilestone) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostMilestoneNameLengthRule:
    max_length: int

    def check(self, item: QueryCostMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostMilestoneValidator:
    """Runs every rule of a query cost milestone."""

    rules: list[QueryCostMilestoneRule]

    def validate(self, item: QueryCostMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_milestone_validator() -> QueryCostMilestoneValidator:
    return QueryCostMilestoneValidator(
        rules=[QueryCostMilestonePartitionLengthRule(max_length=3600), QueryCostMilestoneCodeLengthRule(max_length=255), QueryCostMilestoneCodePrefixRule(prefix="X"), QueryCostMilestoneNameLengthRule(max_length=80)],
    )


class QueryCostMilestoneStore(Protocol):
    """Keeps query cost milestones by code."""

    def find(self, code: str) -> QueryCostMilestone | None: ...

    def save(self, item: QueryCostMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostMilestone]: ...


@dataclass
class MemoryQueryCostMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostMilestone]
    order: list[str]

    def find(self, code: str) -> QueryCostMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostMilestone) -> None:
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

    def list(self) -> list[QueryCostMilestone]:
        out: list[QueryCostMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_milestone_store() -> QueryCostMilestoneStore:
    return MemoryQueryCostMilestoneStore(items={}, order=[])


@dataclass
class CachedQueryCostMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostMilestoneStore
    entries: dict[str, QueryCostMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostMilestone]:
        return self.inner.list()


def new_cached_query_cost_milestone_store(
    inner: MemoryQueryCostMilestoneStore,
    ttl: int,
    clock: Clock,
) -> QueryCostMilestoneStore:
    return CachedQueryCostMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryCostMilestoneQuery:
    """Selects query cost milestones. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostMilestone]) -> list[QueryCostMilestone]:
        matched: list[QueryCostMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_milestones(
    store: QueryCostMilestoneStore,
    query: QueryCostMilestoneQuery,
) -> list[QueryCostMilestone]:
    return query.apply(store.list())


class QueryCostMilestoneFactor(Protocol):
    """One step of the query cost milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostMilestone, value: float) -> float: ...


@dataclass
class RoundingQueryCostMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedQueryCostMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryCostMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameQueryCostMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: QueryCostMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumQueryCostMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapQueryCostMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryCostMilestoneEngine:
    """Runs the query cost milestone steps in order and keeps a trace of each."""

    steps: list[QueryCostMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostMilestone) -> float:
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

    def evaluate_all(self, items: list[QueryCostMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_milestone_engine(flags: Registry) -> QueryCostMilestoneEngine:
    return QueryCostMilestoneEngine(
        steps=[RoundingQueryCostMilestoneAdjuster(step=1.0), FlaggedQueryCostMilestoneAdjuster(flags=flags, flag="query-cost-milestone-rolling", percent=-2.3), TieredQueryCostMilestoneAdjuster(bounds=[4758.0, 8360.0], rates=[0.82, 0.8]), NameQueryCostMilestoneAdjuster(factors={"west": 0.71, "online": 1.0}), MinimumQueryCostMilestoneAdjuster(minimum=42.8), CapQueryCostMilestoneAdjuster(cap=9634.0)],
        trace=[],
        floor=3.8,
        ceiling=45130.3,
    )


@dataclass
class QueryCostMilestoneView:
    """How screens and exports show a query cost milestone."""

    code_text: str
    name: str
    notes: str
    partition: str
    summary_text: str
    retries: str
    status_label: str


def to_query_cost_milestone_view(item: QueryCostMilestone) -> QueryCostMilestoneView:
    return QueryCostMilestoneView(
        code_text=truncate(item.code, 40),
        name=item.name,
        notes=item.notes,
        partition=item.partition,
        summary_text=truncate(item.summary, 64),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_milestone_views(items: list[QueryCostMilestone]) -> list[QueryCostMilestoneView]:
    views: list[QueryCostMilestoneView] = []
    for item in items:
        views.append(to_query_cost_milestone_view(item))
    return views


def sum_query_cost_milestone_view(view: QueryCostMilestoneView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class QueryCostMilestoneCoordinator:
    """Moves query cost milestones through their life cycle and keeps a journal of what it did."""

    store: QueryCostMilestoneStore
    validator: QueryCostMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_query_cost_milestone_coordinator(
    store: QueryCostMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> QueryCostMilestoneCoordinator:
    return QueryCostMilestoneCoordinator(
        store=store,
        validator=default_query_cost_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_milestone_engine(flags),
    )


def query_cost_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45541.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45541.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_query_cost_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_query_cost_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_storage_tier_targets_for_milestone(items: list[StorageTierTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_query_cost_milestones_from_target(items: list[StorageTierTarget]) -> list[QueryCostMilestone]:
    out: list[QueryCostMilestone] = []
    for item in items:
        derived = new_query_cost_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_query_cost_milestone(item: QueryCostMilestone) -> str:
    return classify_storage_tier_threshold(item.measured_value())
