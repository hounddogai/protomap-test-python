"""Query plan summaries: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_score.pending_query_plan_audit import (
    pending_query_plan_audit_bucket,
)
from acme_data.domains.semantic.query_plan.plan_score.scheduled_query_plan_score import ScheduledQueryPlanScore
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryPlanSummaryStatus(StrEnum):
    """Where a query plan summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanSummary:
    """A query plan summary as the query plan team keeps it."""

    code: str
    name: str
    visible: bool
    active: bool
    weight: float
    column: str
    score: float
    currency: str
    status: QueryPlanSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanSummaryStatus) -> bool:
        match self.status:
            case QueryPlanSummaryStatus.IDLE:
                match next_:
                    case QueryPlanSummaryStatus.WARMING:
                        return True
                return False
            case QueryPlanSummaryStatus.WARMING:
                match next_:
                    case QueryPlanSummaryStatus.READY | QueryPlanSummaryStatus.STOPPED:
                        return True
                return False
            case QueryPlanSummaryStatus.READY:
                return next_ == QueryPlanSummaryStatus.DRAINING or next_ == QueryPlanSummaryStatus.STOPPED
            case QueryPlanSummaryStatus.DRAINING:
                match next_:
                    case QueryPlanSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query plan summary'} {self.code}"

    def projected_total(self) -> float:
        return round(self.weight - self.score, 2)

    def copy(self) -> QueryPlanSummary:
        return QueryPlanSummary(
            code=self.code,
            name=self.name,
            visible=self.visible,
            active=self.active,
            weight=self.weight,
            column=self.column,
            score=self.score,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_plan_summary(code: str, name: str) -> QueryPlanSummary:
    """Starts a query plan summary in status idle."""
    return QueryPlanSummary(
        code=code,
        name=name,
        visible=False,
        active=False,
        weight=0.0,
        column="",
        score=0.0,
        currency="",
        status=QueryPlanSummaryStatus.IDLE,
    )


class QueryPlanSummaryRule(Protocol):
    """A rule a query plan summary must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanSummary) -> list[str]: ...


@dataclass
class QueryPlanSummaryCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanSummaryCurrencyLengthRule:
    max_length: int

    def check(self, item: QueryPlanSummary) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanSummaryColumnLengthRule:
    max_length: int

    def check(self, item: QueryPlanSummary) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanSummaryWeightRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanSummary) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanSummaryValidator:
    """Runs every rule of a query plan summary."""

    rules: list[QueryPlanSummaryRule]

    def validate(self, item: QueryPlanSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_summary_validator() -> QueryPlanSummaryValidator:
    return QueryPlanSummaryValidator(
        rules=[QueryPlanSummaryCodePrefixRule(prefix="OPS"), QueryPlanSummaryCurrencyLengthRule(max_length=16), QueryPlanSummaryColumnLengthRule(max_length=80), QueryPlanSummaryWeightRangeRule(min=8.8, max=166.9)],
    )


class QueryPlanSummaryAdjuster(Protocol):
    """One step of the query plan summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanSummary, value: float) -> float: ...


@dataclass
class MinimumQueryPlanSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentQueryPlanSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryPlanSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameQueryPlanSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: QueryPlanSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryPlanSummaryEngine:
    """Runs the query plan summary steps in order and keeps a trace of each."""

    steps: list[QueryPlanSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanSummary) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[QueryPlanSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_summary_engine() -> QueryPlanSummaryEngine:
    return QueryPlanSummaryEngine(
        steps=[MinimumQueryPlanSummaryAdjuster(minimum=13.6), PercentQueryPlanSummaryAdjuster(percent=6.8), RoundingQueryPlanSummaryAdjuster(step=1.0), NameQueryPlanSummaryAdjuster(factors={"retail": 0.8, "online": 1.0, "west": 0.96})],
        trace=[],
        floor=2.2,
        ceiling=27136.9,
    )


@dataclass
class QueryPlanSummaryView:
    """How screens and exports show a query plan summary."""

    code: str
    name_text: str
    visible: str
    active_text: str
    weight: str
    column_text: str
    score: str
    currency: str
    status_label: str


def to_query_plan_summary_view(item: QueryPlanSummary) -> QueryPlanSummaryView:
    return QueryPlanSummaryView(
        code=item.code,
        name_text=truncate(item.name, 40),
        visible=f"{item.visible}",
        active_text=f"{item.active}",
        weight=format(item.weight, ".2f"),
        column_text=item.column,
        score=format(item.score, ".2f"),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_summary_views(items: list[QueryPlanSummary]) -> list[QueryPlanSummaryView]:
    views: list[QueryPlanSummaryView] = []
    for item in items:
        views.append(to_query_plan_summary_view(item))
    return views


def sum_query_plan_summary_view(view: QueryPlanSummaryView) -> float:
    parsed_weight = float(view.weight)
    parsed_score = float(view.score)
    return parsed_weight + parsed_score


def classify_query_plan_summary(score: float) -> str:
    """Names the band a query plan summary score falls in."""
    if score < 3.7:
        return "minimal"
    if score < 75.8:
        return "high"
    return "elevated"


def query_plan_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_query_plan_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def query_plan_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_query_plan_scores_for_summary(items: list[ScheduledQueryPlanScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_query_plan_summaries_from_score(items: list[ScheduledQueryPlanScore]) -> list[QueryPlanSummary]:
    out: list[QueryPlanSummary] = []
    for item in items:
        derived = new_query_plan_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_query_plan_summary(item: QueryPlanSummary) -> str:
    return pending_query_plan_audit_bucket(item.projected_total())
