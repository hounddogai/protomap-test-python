"""Query plan assignments: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanAssignmentStatus(StrEnum):
    """Where a query plan assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanAssignment:
    """One query plan assignment, with what the planners need to act on it."""

    code: str
    label: str
    batch_size: int
    dataset_id: str
    owner_id: str
    checksum: str
    phone: str
    status: QueryPlanAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanAssignmentStatus) -> bool:
        match self.status:
            case QueryPlanAssignmentStatus.IDLE:
                return next_ == QueryPlanAssignmentStatus.READY or next_ == QueryPlanAssignmentStatus.DRAINING
            case QueryPlanAssignmentStatus.WARMING:
                return next_ == QueryPlanAssignmentStatus.READY or next_ == QueryPlanAssignmentStatus.STOPPED
            case QueryPlanAssignmentStatus.READY:
                match next_:
                    case QueryPlanAssignmentStatus.STOPPED:
                        return True
                return False
            case QueryPlanAssignmentStatus.DRAINING:
                return next_ == QueryPlanAssignmentStatus.STOPPED
        return False

    def move_to(self, next_: QueryPlanAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'query plan assignment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> QueryPlanAssignment:
        return QueryPlanAssignment(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            dataset_id=self.dataset_id,
            owner_id=self.owner_id,
            checksum=self.checksum,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_assignment(code: str, label: str) -> QueryPlanAssignment:
    """Starts a query plan assignment in status idle."""
    return QueryPlanAssignment(
        code=code,
        label=label,
        batch_size=0,
        dataset_id="",
        owner_id="",
        checksum="",
        phone="",
        status=QueryPlanAssignmentStatus.IDLE,
    )


class QueryPlanAssignmentRule(Protocol):
    """A rule a query plan assignment must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanAssignment) -> list[str]: ...


@dataclass
class QueryPlanAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: QueryPlanAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanAssignmentDatasetIdLengthRule:
    max_length: int

    def check(self, item: QueryPlanAssignment) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanAssignmentRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanAssignmentOwnerIdLengthRule:
    max_length: int

    def check(self, item: QueryPlanAssignment) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanAssignmentValidator:
    """Runs every rule of a query plan assignment."""

    rules: list[QueryPlanAssignmentRule]

    def validate(self, item: QueryPlanAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_assignment_validator() -> QueryPlanAssignmentValidator:
    return QueryPlanAssignmentValidator(
        rules=[QueryPlanAssignmentCodePrefixRule(prefix="Q"), QueryPlanAssignmentLabelLengthRule(max_length=16), QueryPlanAssignmentDatasetIdLengthRule(max_length=255), QueryPlanAssignmentRequiredCodeRule(message="query plan assignment needs this field"), QueryPlanAssignmentOwnerIdLengthRule(max_length=16)],
    )


@dataclass
class QueryPlanAssignmentView:
    """How screens and exports show a query plan assignment."""

    code: str
    label: str
    batch_size: str
    dataset_id: str
    owner_id: str
    checksum: str
    phone_text: str
    status_label: str


def to_query_plan_assignment_view(item: QueryPlanAssignment) -> QueryPlanAssignmentView:
    return QueryPlanAssignmentView(
        code=item.code,
        label=item.label,
        batch_size=str(item.batch_size),
        dataset_id=item.dataset_id,
        owner_id=item.owner_id,
        checksum=item.checksum,
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_assignment_views(items: list[QueryPlanAssignment]) -> list[QueryPlanAssignmentView]:
    views: list[QueryPlanAssignmentView] = []
    for item in items:
        views.append(to_query_plan_assignment_view(item))
    return views


def sum_query_plan_assignment_view(view: QueryPlanAssignmentView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class QueryPlanAssignmentReport:
    """Totals of query plan assignments by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_query_plan_assignment_report(
    title: str,
    items: list[QueryPlanAssignment],
    clock: Clock,
) -> QueryPlanAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_plan_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_query_plan_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
