"""Query cost proposals: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostProposalStatus(StrEnum):
    """Where a query cost proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryCostProposal:
    """A query cost proposal. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    contact_email: str
    weight: float
    ends_at: int
    duration_minutes: int
    ceiling: float
    minimum: float
    tags: list[str]
    status: QueryCostProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryCostProposalStatus) -> bool:
        match self.status:
            case QueryCostProposalStatus.PLANNED:
                match next_:
                    case QueryCostProposalStatus.CANCELLED:
                        return True
                return False
            case QueryCostProposalStatus.SCHEDULED:
                return next_ == QueryCostProposalStatus.COMPLETED
            case QueryCostProposalStatus.IN_PROGRESS:
                match next_:
                    case QueryCostProposalStatus.COMPLETED | QueryCostProposalStatus.CANCELLED:
                        return True
                return False
            case QueryCostProposalStatus.COMPLETED:
                return next_ == QueryCostProposalStatus.CANCELLED
        return False

    def move_to(self, next_: QueryCostProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'query cost proposal'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.ends_at) - float(self.duration_minutes), 2)

    def copy(self) -> QueryCostProposal:
        return QueryCostProposal(
            code=self.code,
            label=self.label,
            segment=self.segment,
            contact_email=self.contact_email,
            weight=self.weight,
            ends_at=self.ends_at,
            duration_minutes=self.duration_minutes,
            ceiling=self.ceiling,
            minimum=self.minimum,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_query_cost_proposal(code: str, label: str) -> QueryCostProposal:
    """Starts a query cost proposal in status planned."""
    return QueryCostProposal(
        code=code,
        label=label,
        segment="",
        contact_email="",
        weight=0.0,
        ends_at=0,
        duration_minutes=0,
        ceiling=0.0,
        minimum=0.0,
        tags=[],
        status=QueryCostProposalStatus.PLANNED,
    )


class QueryCostProposalRule(Protocol):
    """A rule a query cost proposal must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostProposal) -> list[str]: ...


@dataclass
class QueryCostProposalRequiredCodeRule:
    message: str

    def check(self, item: QueryCostProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostProposalDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostProposal) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class QueryCostProposalRequiredLabelRule:
    message: str

    def check(self, item: QueryCostProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostProposalValidator:
    """Runs every rule of a query cost proposal."""

    rules: list[QueryCostProposalRule]

    def validate(self, item: QueryCostProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_proposal_validator() -> QueryCostProposalValidator:
    return QueryCostProposalValidator(
        rules=[QueryCostProposalRequiredCodeRule(message="query cost proposal needs a value"), QueryCostProposalDurationMinutesRangeRule(min=32, max=1000), QueryCostProposalRequiredLabelRule(message="query cost proposal needs an entry")],
    )


class QueryCostProposalStore(Protocol):
    """Keeps query cost proposals by code."""

    def find(self, code: str) -> QueryCostProposal | None: ...

    def save(self, item: QueryCostProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostProposal]: ...


@dataclass
class MemoryQueryCostProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostProposal]
    order: list[str]

    def find(self, code: str) -> QueryCostProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostProposal) -> None:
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

    def list(self) -> list[QueryCostProposal]:
        out: list[QueryCostProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_proposal_store() -> QueryCostProposalStore:
    return MemoryQueryCostProposalStore(items={}, order=[])


@dataclass
class CachedQueryCostProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostProposalStore
    entries: dict[str, QueryCostProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostProposal]:
        return self.inner.list()


def new_cached_query_cost_proposal_store(
    inner: MemoryQueryCostProposalStore,
    ttl: int,
    clock: Clock,
) -> QueryCostProposalStore:
    return CachedQueryCostProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostProposalQuery:
    """Selects query cost proposals. Empty fields match all."""

    segment: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostProposal) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostProposal]) -> list[QueryCostProposal]:
        matched: list[QueryCostProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_proposals(
    store: QueryCostProposalStore,
    query: QueryCostProposalQuery,
) -> list[QueryCostProposal]:
    return query.apply(store.list())


class QueryCostProposalModifier(Protocol):
    """One step of the query cost proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostProposal, value: float) -> float: ...


@dataclass
class SegmentQueryCostProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: QueryCostProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryCostProposalCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: QueryCostProposal, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class MinimumQueryCostProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentQueryCostProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQueryCostProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQueryCostProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryCostProposalEngine:
    """Runs the query cost proposal steps in order and keeps a trace of each."""

    steps: list[QueryCostProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostProposal) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_proposal_engine() -> QueryCostProposalEngine:
    return QueryCostProposalEngine(
        steps=[SegmentQueryCostProposalAdjuster(factors={"west": 1.16, "online": 1.02, "east": 1.26}), QueryCostProposalCeilingOffsetAdjuster(weight=1.14), MinimumQueryCostProposalAdjuster(minimum=39.7), PercentQueryCostProposalAdjuster(percent=4.6), CapQueryCostProposalAdjuster(cap=7278.0), TieredQueryCostProposalAdjuster(bounds=[3473.0, 4062.0], rates=[0.83, 1.03])],
        trace=[],
        floor=2.7,
        ceiling=41862.6,
    )


@dataclass
class QueryCostProposalView:
    """How screens and exports show a query cost proposal."""

    code: str
    label: str
    segment: str
    contact_email: str
    weight: str
    ends_at: str
    duration_minutes: str
    ceiling: str
    minimum: str
    status_label: str


def to_query_cost_proposal_view(item: QueryCostProposal) -> QueryCostProposalView:
    return QueryCostProposalView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 64),
        segment=item.segment,
        contact_email=truncate(item.contact_email, 120),
        weight=format(item.weight, ".2f"),
        ends_at=str(item.ends_at),
        duration_minutes=str(item.duration_minutes),
        ceiling=format(item.ceiling, ".2f"),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_proposal_views(items: list[QueryCostProposal]) -> list[QueryCostProposalView]:
    views: list[QueryCostProposalView] = []
    for item in items:
        views.append(to_query_cost_proposal_view(item))
    return views


def sum_query_cost_proposal_view(view: QueryCostProposalView) -> float:
    parsed_weight = float(view.weight)
    parsed_ends_at = int(view.ends_at)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_weight + float(parsed_ends_at) + float(parsed_duration_minutes)


@dataclass
class QueryCostProposalReport:
    """Totals of query cost proposals by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_query_cost_proposal_report(
    title: str,
    items: list[QueryCostProposal],
    clock: Clock,
) -> QueryCostProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryCostProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_query_cost_proposal(score: float) -> str:
    """Names the band a query cost proposal score falls in."""
    if score < 74.8:
        return "medium"
    if score < 99.0:
        return "minimal"
    return "ok"


def query_cost_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_query_cost_proposal_code(code: str) -> str:
    """Puts a query cost proposal code in its canonical QCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCP-"):
        return clean
    return f"QCP-{clean.replace(' ', '-')}"


def query_cost_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24126.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24126.0:
            break
        spent += amount
        accepted += 1
    return accepted
