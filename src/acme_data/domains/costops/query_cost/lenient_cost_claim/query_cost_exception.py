"""Query cost exceptions: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_assignment.adaptive_idle_cluster_request import (
    AdaptiveIdleClusterRequest,
    adaptive_idle_cluster_request_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostExceptionStatus(StrEnum):
    """Where a query cost exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostException:
    """A query cost exception. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    notes: str
    archived: bool
    region: str
    dataset_id: str
    checksum: str
    country: str
    status: QueryCostExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostExceptionStatus) -> bool:
        match self.status:
            case QueryCostExceptionStatus.DRAFT:
                return next_ == QueryCostExceptionStatus.PENDING or next_ == QueryCostExceptionStatus.ACTIVE
            case QueryCostExceptionStatus.PENDING:
                return next_ == QueryCostExceptionStatus.ACTIVE or next_ == QueryCostExceptionStatus.CLOSED
            case QueryCostExceptionStatus.ACTIVE:
                match next_:
                    case QueryCostExceptionStatus.SUSPENDED | QueryCostExceptionStatus.CLOSED:
                        return True
                return False
            case QueryCostExceptionStatus.SUSPENDED:
                return next_ == QueryCostExceptionStatus.CLOSED
        return False

    def move_to(self, next_: QueryCostExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> QueryCostException:
        return QueryCostException(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            notes=self.notes,
            archived=self.archived,
            region=self.region,
            dataset_id=self.dataset_id,
            checksum=self.checksum,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_query_cost_exception(code: str, title: str) -> QueryCostException:
    """Starts a query cost exception in status draft."""
    return QueryCostException(
        code=code,
        title=title,
        threshold=0.0,
        notes="",
        archived=False,
        region="",
        dataset_id="",
        checksum="",
        country="",
        status=QueryCostExceptionStatus.DRAFT,
    )


class QueryCostExceptionRule(Protocol):
    """A rule a query cost exception must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostException) -> list[str]: ...


@dataclass
class QueryCostExceptionRequiredCodeRule:
    message: str

    def check(self, item: QueryCostException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostExceptionCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostExceptionRegionLengthRule:
    max_length: int

    def check(self, item: QueryCostException) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostExceptionTitleLengthRule:
    max_length: int

    def check(self, item: QueryCostException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostExceptionRequiredNotesRule:
    message: str

    def check(self, item: QueryCostException) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostExceptionNotesLengthRule:
    max_length: int

    def check(self, item: QueryCostException) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostExceptionValidator:
    """Runs every rule of a query cost exception."""

    rules: list[QueryCostExceptionRule]

    def validate(self, item: QueryCostException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_exception_validator() -> QueryCostExceptionValidator:
    return QueryCostExceptionValidator(
        rules=[QueryCostExceptionRequiredCodeRule(message="query cost exception needs an entry"), QueryCostExceptionCodeLengthRule(max_length=1000), QueryCostExceptionRegionLengthRule(max_length=16), QueryCostExceptionTitleLengthRule(max_length=120), QueryCostExceptionRequiredNotesRule(message="query cost exception needs a value"), QueryCostExceptionNotesLengthRule(max_length=1000)],
    )


class QueryCostExceptionModifier(Protocol):
    """One step of the query cost exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostException, value: float) -> float: ...


@dataclass
class QueryCostExceptionThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: QueryCostException, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentQueryCostExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionQueryCostExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: QueryCostException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryCostExceptionEngine:
    """Runs the query cost exception steps in order and keeps a trace of each."""

    steps: list[QueryCostExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostException) -> float:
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

    def evaluate_all(self, items: list[QueryCostException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_exception_engine() -> QueryCostExceptionEngine:
    return QueryCostExceptionEngine(
        steps=[QueryCostExceptionThresholdOffsetAdjuster(weight=0.75), PercentQueryCostExceptionAdjuster(percent=-13.2), RegionQueryCostExceptionAdjuster(factors={"west": 1.21})],
        trace=[],
        floor=4.8,
        ceiling=24898.3,
    )


@dataclass
class QueryCostExceptionView:
    """How screens and exports show a query cost exception."""

    code: str
    title: str
    threshold: str
    notes: str
    archived: str
    region: str
    dataset_id: str
    checksum: str
    country_text: str
    status_label: str


def to_query_cost_exception_view(item: QueryCostException) -> QueryCostExceptionView:
    return QueryCostExceptionView(
        code=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        notes=item.notes,
        archived=f"{item.archived}",
        region=item.region,
        dataset_id=item.dataset_id,
        checksum=item.checksum,
        country_text=truncate(item.country, 40),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_exception_views(items: list[QueryCostException]) -> list[QueryCostExceptionView]:
    views: list[QueryCostExceptionView] = []
    for item in items:
        views.append(to_query_cost_exception_view(item))
    return views


def sum_query_cost_exception_view(view: QueryCostExceptionView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


@dataclass
class QueryCostExceptionReport:
    """Totals of query cost exceptions by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_query_cost_exception_report(
    title: str,
    items: list[QueryCostException],
    clock: Clock,
) -> QueryCostExceptionReport:
    groups: dict[str, list[QueryCostException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return QueryCostExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_cost_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77599.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77599.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_query_cost_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_idle_cluster_requests_for_exception(
    items: list[AdaptiveIdleClusterRequest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_query_cost_exceptions_from_request(items: list[AdaptiveIdleClusterRequest]) -> list[QueryCostException]:
    out: list[QueryCostException] = []
    for item in items:
        derived = new_query_cost_exception(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_query_cost_exception(item: QueryCostException) -> float:
    return adaptive_idle_cluster_request_weight(7, True)
