"""Query plan reservations: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.tier.cache_entry_allocation import cache_entry_allocation_weight
from acme_data.domains.semantic.cache_entry.tier.cache_entry_exception import CacheEntryException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanReservationStatus(StrEnum):
    """Where a query plan reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryPlanReservation:
    """A query plan reservation. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    priority: int
    owner_id: str
    version: int
    status: QueryPlanReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanReservationStatus) -> bool:
        match self.status:
            case QueryPlanReservationStatus.PLANNED:
                return next_ == QueryPlanReservationStatus.SCHEDULED or next_ == QueryPlanReservationStatus.COMPLETED
            case QueryPlanReservationStatus.SCHEDULED:
                match next_:
                    case QueryPlanReservationStatus.IN_PROGRESS | QueryPlanReservationStatus.CANCELLED:
                        return True
                return False
            case QueryPlanReservationStatus.IN_PROGRESS:
                match next_:
                    case QueryPlanReservationStatus.COMPLETED | QueryPlanReservationStatus.CANCELLED:
                        return True
                return False
            case QueryPlanReservationStatus.COMPLETED:
                match next_:
                    case QueryPlanReservationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(float(self.priority) + float(self.version), 2)

    def copy(self) -> QueryPlanReservation:
        return QueryPlanReservation(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            priority=self.priority,
            owner_id=self.owner_id,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_plan_reservation(code: str, title: str) -> QueryPlanReservation:
    """Starts a query plan reservation in status planned."""
    return QueryPlanReservation(
        code=code,
        title=title,
        attributes={},
        priority=0,
        owner_id="",
        version=0,
        status=QueryPlanReservationStatus.PLANNED,
    )


class QueryPlanReservationRule(Protocol):
    """A rule a query plan reservation must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanReservation) -> list[str]: ...


@dataclass
class QueryPlanReservationCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanReservationOwnerIdLengthRule:
    max_length: int

    def check(self, item: QueryPlanReservation) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanReservationRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanReservationCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanReservationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: QueryPlanReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class QueryPlanReservationRequiredTitleRule:
    message: str

    def check(self, item: QueryPlanReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanReservationValidator:
    """Runs every rule of a query plan reservation."""

    rules: list[QueryPlanReservationRule]

    def validate(self, item: QueryPlanReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_reservation_validator() -> QueryPlanReservationValidator:
    return QueryPlanReservationValidator(
        rules=[QueryPlanReservationCodePrefixRule(prefix="Q"), QueryPlanReservationOwnerIdLengthRule(max_length=255), QueryPlanReservationRequiredCodeRule(message="query plan reservation needs an entry"), QueryPlanReservationCodeLengthRule(max_length=32), QueryPlanReservationAllowedTitleRule(allowed=["seasonal", "weighted"]), QueryPlanReservationRequiredTitleRule(message="query plan reservation needs an entry")],
    )


class QueryPlanReservationModifier(Protocol):
    """One step of the query plan reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanReservation, value: float) -> float: ...


@dataclass
class QueryPlanReservationPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: QueryPlanReservation, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredQueryPlanReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingQueryPlanReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleQueryPlanReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryPlanReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapQueryPlanReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryPlanReservationEngine:
    """Runs the query plan reservation steps in order and keeps a trace of each."""

    steps: list[QueryPlanReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryPlanReservation) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[QueryPlanReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_plan_reservation_engine() -> QueryPlanReservationEngine:
    return QueryPlanReservationEngine(
        steps=[QueryPlanReservationPriorityOffsetAdjuster(weight=1.4), TieredQueryPlanReservationAdjuster(bounds=[1524.0, 7597.0], rates=[1.01, 1.01]), RoundingQueryPlanReservationAdjuster(step=0.1), TitleQueryPlanReservationAdjuster(factors={"north": 0.79, "online": 0.96}), CapQueryPlanReservationAdjuster(cap=40579.0)],
        trace=[],
        floor=0.3,
        ceiling=64778.6,
    )


@dataclass
class QueryPlanReservationView:
    """How screens and exports show a query plan reservation."""

    code_text: str
    title: str
    priority: str
    owner_id: str
    version: str
    status_label: str


def to_query_plan_reservation_view(item: QueryPlanReservation) -> QueryPlanReservationView:
    return QueryPlanReservationView(
        code_text=item.code,
        title=item.title,
        priority=str(item.priority),
        owner_id=truncate(item.owner_id, 120),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_reservation_views(items: list[QueryPlanReservation]) -> list[QueryPlanReservationView]:
    views: list[QueryPlanReservationView] = []
    for item in items:
        views.append(to_query_plan_reservation_view(item))
    return views


def sum_query_plan_reservation_view(view: QueryPlanReservationView) -> float:
    parsed_priority = int(view.priority)
    parsed_version = int(view.version)
    return float(parsed_priority) + float(parsed_version)


@dataclass
class QueryPlanReservationReport:
    """Totals of query plan reservations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_query_plan_reservation_report(
    title: str,
    items: list[QueryPlanReservation],
    clock: Clock,
) -> QueryPlanReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_plan_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_query_plan_reservation_code(code: str) -> str:
    """Puts a query plan reservation code in its canonical QPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPR-"):
        return clean
    return f"QPR-{clean.replace(' ', '-')}"


def summarize_cache_entry_exceptions_for_reservation(items: list[CacheEntryException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_query_plan_reservations_from_exception(items: list[CacheEntryException]) -> list[QueryPlanReservation]:
    out: list[QueryPlanReservation] = []
    for item in items:
        derived = new_query_plan_reservation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_query_plan_reservation(item: QueryPlanReservation) -> float:
    return cache_entry_allocation_weight(8, True)
