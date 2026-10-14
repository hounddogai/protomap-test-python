"""Query cost checkpoints: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.checkpoint.regional_chargeback_reservation import (
    RegionalChargebackReservation,
    regional_chargeback_reservation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostCheckpointStatus(StrEnum):
    """Where a query cost checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryCostCheckpoint:
    """The record of a query cost checkpoint and its current status."""

    code: str
    label: str
    owner_id: str
    maximum: float
    margin: float
    country: str
    null_ratio: float
    attempts: int
    status: QueryCostCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostCheckpointStatus) -> bool:
        match self.status:
            case QueryCostCheckpointStatus.REQUESTED:
                return next_ == QueryCostCheckpointStatus.GRANTED or next_ == QueryCostCheckpointStatus.REVOKED
            case QueryCostCheckpointStatus.GRANTED:
                return next_ == QueryCostCheckpointStatus.REVOKED or next_ == QueryCostCheckpointStatus.EXPIRED
            case QueryCostCheckpointStatus.REVOKED:
                match next_:
                    case QueryCostCheckpointStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(self.maximum + float(self.attempts), 2)

    def copy(self) -> QueryCostCheckpoint:
        return QueryCostCheckpoint(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            maximum=self.maximum,
            margin=self.margin,
            country=self.country,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_query_cost_checkpoint(code: str, label: str) -> QueryCostCheckpoint:
    """Starts a query cost checkpoint in status requested."""
    return QueryCostCheckpoint(
        code=code,
        label=label,
        owner_id="",
        maximum=0.0,
        margin=0.0,
        country="",
        null_ratio=0.0,
        attempts=0,
        status=QueryCostCheckpointStatus.REQUESTED,
    )


class QueryCostCheckpointRule(Protocol):
    """A rule a query cost checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostCheckpoint) -> list[str]: ...


@dataclass
class QueryCostCheckpointAllowedLabelRule:
    allowed: list[str]

    def check(self, item: QueryCostCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class QueryCostCheckpointRequiredCountryRule:
    message: str

    def check(self, item: QueryCostCheckpoint) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostCheckpointCountryLengthRule:
    max_length: int

    def check(self, item: QueryCostCheckpoint) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostCheckpointRequiredOwnerIdRule:
    message: str

    def check(self, item: QueryCostCheckpoint) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostCheckpointValidator:
    """Runs every rule of a query cost checkpoint."""

    rules: list[QueryCostCheckpointRule]

    def validate(self, item: QueryCostCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_checkpoint_validator() -> QueryCostCheckpointValidator:
    return QueryCostCheckpointValidator(
        rules=[QueryCostCheckpointAllowedLabelRule(allowed=["lenient"]), QueryCostCheckpointRequiredCountryRule(message="query cost checkpoint needs this field"), QueryCostCheckpointCountryLengthRule(max_length=64), QueryCostCheckpointRequiredOwnerIdRule(message="query cost checkpoint needs an entry")],
    )


class QueryCostCheckpointStore(Protocol):
    """Keeps query cost checkpoints by code."""

    def find(self, code: str) -> QueryCostCheckpoint | None: ...

    def save(self, item: QueryCostCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostCheckpoint]: ...


@dataclass
class MemoryQueryCostCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostCheckpoint]
    order: list[str]

    def find(self, code: str) -> QueryCostCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostCheckpoint) -> None:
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

    def list(self) -> list[QueryCostCheckpoint]:
        out: list[QueryCostCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_checkpoint_store() -> QueryCostCheckpointStore:
    return MemoryQueryCostCheckpointStore(items={}, order=[])


@dataclass
class CachedQueryCostCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostCheckpointStore
    entries: dict[str, QueryCostCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostCheckpoint]:
        return self.inner.list()


def new_cached_query_cost_checkpoint_store(
    inner: MemoryQueryCostCheckpointStore,
    ttl: int,
    clock: Clock,
) -> QueryCostCheckpointStore:
    return CachedQueryCostCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryCostCheckpointQuery:
    """Selects query cost checkpoints. Empty fields match all."""

    country: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostCheckpoint) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostCheckpoint]) -> list[QueryCostCheckpoint]:
        matched: list[QueryCostCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_checkpoints(
    store: QueryCostCheckpointStore,
    query: QueryCostCheckpointQuery,
) -> list[QueryCostCheckpoint]:
    return query.apply(store.list())


class QueryCostCheckpointStep(Protocol):
    """One step of the query cost checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostCheckpoint, value: float) -> float: ...


@dataclass
class RoundingQueryCostCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentQueryCostCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQueryCostCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostCheckpointEngine:
    """Runs the query cost checkpoint steps in order and keeps a trace of each."""

    steps: list[QueryCostCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryCostCheckpoint) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_cost_checkpoint_engine(flags: Registry) -> QueryCostCheckpointEngine:
    return QueryCostCheckpointEngine(
        steps=[RoundingQueryCostCheckpointAdjuster(step=5.0), PercentQueryCostCheckpointAdjuster(percent=12.1), FlaggedQueryCostCheckpointAdjuster(flags=flags, flag="query-cost-checkpoint-default", percent=0.7)],
        trace=[],
        floor=0.2,
        ceiling=56520.8,
    )


@dataclass
class QueryCostCheckpointView:
    """How screens and exports show a query cost checkpoint."""

    code: str
    label: str
    owner_id_text: str
    maximum: str
    margin: str
    country: str
    null_ratio: str
    attempts: str
    status_label: str


def to_query_cost_checkpoint_view(item: QueryCostCheckpoint) -> QueryCostCheckpointView:
    return QueryCostCheckpointView(
        code=item.code,
        label=item.label,
        owner_id_text=truncate(item.owner_id, 64),
        maximum=format(item.maximum, ".2f"),
        margin=format(item.margin, ".2f"),
        country=item.country,
        null_ratio=format(item.null_ratio, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_checkpoint_views(items: list[QueryCostCheckpoint]) -> list[QueryCostCheckpointView]:
    views: list[QueryCostCheckpointView] = []
    for item in items:
        views.append(to_query_cost_checkpoint_view(item))
    return views


def sum_query_cost_checkpoint_view(view: QueryCostCheckpointView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_margin = float(view.margin)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_maximum + parsed_margin + parsed_null_ratio


def probe_query_cost_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95696.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95696.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_chargeback_reservations_for_checkpoint(
    items: list[RegionalChargebackReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_query_cost_checkpoints_from_reservation(
    items: list[RegionalChargebackReservation],
) -> list[QueryCostCheckpoint]:
    out: list[QueryCostCheckpoint] = []
    for item in items:
        derived = new_query_cost_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_query_cost_checkpoint(item: QueryCostCheckpoint) -> float:
    return regional_chargeback_reservation_weight(4, True)
