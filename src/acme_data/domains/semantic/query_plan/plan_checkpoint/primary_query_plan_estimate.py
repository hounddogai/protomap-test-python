"""Primary query plan estimates: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_template.batched_join_path_schedule import BatchedJoinPathSchedule
from acme_data.domains.semantic.join_path.path_template.fallback_join_path_template import (
    classify_fallback_join_path_template,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryQueryPlanEstimateStatus(StrEnum):
    """Where a primary query plan estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryQueryPlanEstimate:
    """One primary query plan estimate, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    quantity: int
    unit: str
    approved: bool
    cost: float
    duration_minutes: int
    country: str
    owner_team: str
    status: PrimaryQueryPlanEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryPlanEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryPlanEstimateStatus) -> bool:
        match self.status:
            case PrimaryQueryPlanEstimateStatus.CREATED:
                match next_:
                    case PrimaryQueryPlanEstimateStatus.VALIDATED:
                        return True
                return False
            case PrimaryQueryPlanEstimateStatus.VALIDATED:
                match next_:
                    case PrimaryQueryPlanEstimateStatus.PUBLISHED | PrimaryQueryPlanEstimateStatus.RETIRED:
                        return True
                return False
            case PrimaryQueryPlanEstimateStatus.PUBLISHED:
                return next_ == PrimaryQueryPlanEstimateStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryQueryPlanEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query plan estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary query plan estimate'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.quantity) - float(self.duration_minutes), 2)

    def copy(self) -> PrimaryQueryPlanEstimate:
        return PrimaryQueryPlanEstimate(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            quantity=self.quantity,
            unit=self.unit,
            approved=self.approved,
            cost=self.cost,
            duration_minutes=self.duration_minutes,
            country=self.country,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_query_plan_estimate(code: str, name: str) -> PrimaryQueryPlanEstimate:
    """Starts a primary query plan estimate in status created."""
    return PrimaryQueryPlanEstimate(
        code=code,
        name=name,
        pinned=False,
        quantity=0,
        unit="",
        approved=False,
        cost=0.0,
        duration_minutes=0,
        country="",
        owner_team="",
        status=PrimaryQueryPlanEstimateStatus.CREATED,
    )


class PrimaryQueryPlanEstimateRule(Protocol):
    """A rule a primary query plan estimate must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryPlanEstimate) -> list[str]: ...


@dataclass
class PrimaryQueryPlanEstimatePinnedGuardRule:
    limit: int

    def check(self, item: PrimaryQueryPlanEstimate) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PrimaryQueryPlanEstimateRequiredCodeRule:
    message: str

    def check(self, item: PrimaryQueryPlanEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryPlanEstimateQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryPlanEstimate) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryQueryPlanEstimateCostRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryQueryPlanEstimate) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQueryPlanEstimateUnitLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryPlanEstimate) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryPlanEstimateNameLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryPlanEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryPlanEstimateValidator:
    """Runs every rule of a primary query plan estimate."""

    rules: list[PrimaryQueryPlanEstimateRule]

    def validate(self, item: PrimaryQueryPlanEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryPlanEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryPlanEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_plan_estimate_validator() -> PrimaryQueryPlanEstimateValidator:
    return PrimaryQueryPlanEstimateValidator(
        rules=[PrimaryQueryPlanEstimatePinnedGuardRule(limit=3600), PrimaryQueryPlanEstimateRequiredCodeRule(message="primary query plan estimate needs an entry"), PrimaryQueryPlanEstimateQuantityRangeRule(min=32, max=64), PrimaryQueryPlanEstimateCostRangeRule(min=2.6, max=2676.3), PrimaryQueryPlanEstimateUnitLengthRule(max_length=16), PrimaryQueryPlanEstimateNameLengthRule(max_length=120)],
    )


class PrimaryQueryPlanEstimateStore(Protocol):
    """Keeps primary query plan estimates by code."""

    def find(self, code: str) -> PrimaryQueryPlanEstimate | None: ...

    def save(self, item: PrimaryQueryPlanEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQueryPlanEstimate]: ...


@dataclass
class MemoryPrimaryQueryPlanEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQueryPlanEstimate]
    order: list[str]

    def find(self, code: str) -> PrimaryQueryPlanEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQueryPlanEstimate) -> None:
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

    def list(self) -> list[PrimaryQueryPlanEstimate]:
        out: list[PrimaryQueryPlanEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_query_plan_estimate_store() -> PrimaryQueryPlanEstimateStore:
    return MemoryPrimaryQueryPlanEstimateStore(items={}, order=[])


@dataclass
class CachedPrimaryQueryPlanEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQueryPlanEstimateStore
    entries: dict[str, PrimaryQueryPlanEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQueryPlanEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQueryPlanEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQueryPlanEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQueryPlanEstimate]:
        return self.inner.list()


def new_cached_primary_query_plan_estimate_store(
    inner: MemoryPrimaryQueryPlanEstimateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQueryPlanEstimateStore:
    return CachedPrimaryQueryPlanEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQueryPlanEstimateQuery:
    """Selects primary query plan estimates. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQueryPlanEstimate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQueryPlanEstimate]) -> list[PrimaryQueryPlanEstimate]:
        matched: list[PrimaryQueryPlanEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_query_plan_estimates(
    store: PrimaryQueryPlanEstimateStore,
    query: PrimaryQueryPlanEstimateQuery,
) -> list[PrimaryQueryPlanEstimate]:
    return query.apply(store.list())


@dataclass
class PrimaryQueryPlanEstimateView:
    """How screens and exports show a primary query plan estimate."""

    code_text: str
    name_text: str
    pinned_text: str
    quantity: str
    unit: str
    approved: str
    cost_text: str
    duration_minutes: str
    country: str
    owner_team: str
    status_label: str


def to_primary_query_plan_estimate_view(item: PrimaryQueryPlanEstimate) -> PrimaryQueryPlanEstimateView:
    return PrimaryQueryPlanEstimateView(
        code_text=truncate(item.code, 120),
        name_text=item.name,
        pinned_text=f"{item.pinned}",
        quantity=str(item.quantity),
        unit=item.unit,
        approved=f"{item.approved}",
        cost_text=format(item.cost, ".2f"),
        duration_minutes=str(item.duration_minutes),
        country=item.country,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_primary_query_plan_estimate_views(
    items: list[PrimaryQueryPlanEstimate],
) -> list[PrimaryQueryPlanEstimateView]:
    views: list[PrimaryQueryPlanEstimateView] = []
    for item in items:
        views.append(to_primary_query_plan_estimate_view(item))
    return views


def sum_primary_query_plan_estimate_view(view: PrimaryQueryPlanEstimateView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_cost = float(view.cost_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_quantity) + parsed_cost + float(parsed_duration_minutes)


@dataclass
class PrimaryQueryPlanEstimateReport:
    """Totals of primary query plan estimates by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_primary_query_plan_estimate_report(
    title: str,
    items: list[PrimaryQueryPlanEstimate],
    clock: Clock,
) -> PrimaryQueryPlanEstimateReport:
    groups: dict[str, list[PrimaryQueryPlanEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryQueryPlanEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PrimaryQueryPlanEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_query_plan_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_query_plan_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_query_plan_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30599.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30599.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_query_plan_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_batched_join_path_schedules_for_estimate(items: list[BatchedJoinPathSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_primary_query_plan_estimates_from_schedule(
    items: list[BatchedJoinPathSchedule],
) -> list[PrimaryQueryPlanEstimate]:
    out: list[PrimaryQueryPlanEstimate] = []
    for item in items:
        derived = new_primary_query_plan_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_primary_query_plan_estimate(item: PrimaryQueryPlanEstimate) -> str:
    return classify_fallback_join_path_template(item.projected_value())
