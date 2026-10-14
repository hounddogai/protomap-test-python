"""Default query plan assignments: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultQueryPlanAssignmentStatus(StrEnum):
    """Where a default query plan assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultQueryPlanAssignment:
    """A default query plan assignment as the query plan team keeps it."""

    code: str
    title: str
    archived: bool
    summary: str
    batch_size: int
    source: str
    column: str
    status: DefaultQueryPlanAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryPlanAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryPlanAssignmentStatus) -> bool:
        match self.status:
            case DefaultQueryPlanAssignmentStatus.CREATED:
                return next_ == DefaultQueryPlanAssignmentStatus.VALIDATED or next_ == DefaultQueryPlanAssignmentStatus.PUBLISHED
            case DefaultQueryPlanAssignmentStatus.VALIDATED:
                match next_:
                    case DefaultQueryPlanAssignmentStatus.PUBLISHED | DefaultQueryPlanAssignmentStatus.RETIRED:
                        return True
                return False
            case DefaultQueryPlanAssignmentStatus.PUBLISHED:
                match next_:
                    case DefaultQueryPlanAssignmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultQueryPlanAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query plan assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> DefaultQueryPlanAssignment:
        return DefaultQueryPlanAssignment(
            code=self.code,
            title=self.title,
            archived=self.archived,
            summary=self.summary,
            batch_size=self.batch_size,
            source=self.source,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_query_plan_assignment(code: str, title: str) -> DefaultQueryPlanAssignment:
    """Starts a default query plan assignment in status created."""
    return DefaultQueryPlanAssignment(
        code=code,
        title=title,
        archived=False,
        summary="",
        batch_size=0,
        source="",
        column="",
        status=DefaultQueryPlanAssignmentStatus.CREATED,
    )


class DefaultQueryPlanAssignmentModifier(Protocol):
    """One step of the default query plan assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQueryPlanAssignment, value: float) -> float: ...


@dataclass
class MinimumDefaultQueryPlanAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultQueryPlanAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultQueryPlanAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultQueryPlanAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultQueryPlanAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultQueryPlanAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultQueryPlanAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultQueryPlanAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceDefaultQueryPlanAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DefaultQueryPlanAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultQueryPlanAssignmentEngine:
    """Runs the default query plan assignment steps in order and keeps a trace of each."""

    steps: list[DefaultQueryPlanAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultQueryPlanAssignment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultQueryPlanAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_query_plan_assignment_engine(flags: Registry) -> DefaultQueryPlanAssignmentEngine:
    return DefaultQueryPlanAssignmentEngine(
        steps=[MinimumDefaultQueryPlanAssignmentAdjuster(minimum=45.5), RoundingDefaultQueryPlanAssignmentAdjuster(step=1.0), FlaggedDefaultQueryPlanAssignmentAdjuster(flags=flags, flag="default-query-plan-assignment-batched", percent=5.9), PercentDefaultQueryPlanAssignmentAdjuster(percent=16.5), SourceDefaultQueryPlanAssignmentAdjuster(factors={"online": 1.06, "retail": 0.73})],
        trace=[],
        floor=0.9,
        ceiling=37193.3,
    )


@dataclass
class DefaultQueryPlanAssignmentView:
    """How screens and exports show a default query plan assignment."""

    code_text: str
    title_text: str
    archived: str
    summary: str
    batch_size: str
    source: str
    column: str
    status_label: str


def to_default_query_plan_assignment_view(item: DefaultQueryPlanAssignment) -> DefaultQueryPlanAssignmentView:
    return DefaultQueryPlanAssignmentView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        archived=f"{item.archived}",
        summary=truncate(item.summary, 64),
        batch_size=str(item.batch_size),
        source=item.source,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_default_query_plan_assignment_views(
    items: list[DefaultQueryPlanAssignment],
) -> list[DefaultQueryPlanAssignmentView]:
    views: list[DefaultQueryPlanAssignmentView] = []
    for item in items:
        views.append(to_default_query_plan_assignment_view(item))
    return views


def sum_default_query_plan_assignment_view(view: DefaultQueryPlanAssignmentView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class DefaultQueryPlanAssignmentReport:
    """Totals of default query plan assignments by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_default_query_plan_assignment_report(
    title: str,
    items: list[DefaultQueryPlanAssignment],
    clock: Clock,
) -> DefaultQueryPlanAssignmentReport:
    groups: dict[str, list[DefaultQueryPlanAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultQueryPlanAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultQueryPlanAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_default_query_plan_assignment(score: float) -> str:
    """Names the band a default query plan assignment score falls in."""
    if score < 52.3:
        return "medium"
    if score < 53.8:
        return "critical"
    if score < 74.5:
        return "ok"
    return "minimal"


def probe_default_query_plan_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-query-plan-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_query_plan_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_query_plan_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9257.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9257.0:
            break
        spent += amount
        accepted += 1
    return accepted
