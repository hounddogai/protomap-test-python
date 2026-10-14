"""Query cost plans: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostPlanStatus(StrEnum):
    """Where a query cost plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostPlan:
    """A query cost plan. Its code is unique within a tenant."""

    code: str
    label: str
    title: str
    external_ref: str
    quantity: int
    attempts: int
    feature_name: str
    source: str
    model_id: str
    status: QueryCostPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostPlanStatus) -> bool:
        match self.status:
            case QueryCostPlanStatus.DRAFT:
                match next_:
                    case QueryCostPlanStatus.ACTIVE:
                        return True
                return False
            case QueryCostPlanStatus.PENDING:
                match next_:
                    case QueryCostPlanStatus.SUSPENDED | QueryCostPlanStatus.CLOSED:
                        return True
                return False
            case QueryCostPlanStatus.ACTIVE:
                match next_:
                    case QueryCostPlanStatus.CLOSED:
                        return True
                return False
            case QueryCostPlanStatus.SUSPENDED:
                return next_ == QueryCostPlanStatus.CLOSED
        return False

    def move_to(self, next_: QueryCostPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(float(self.quantity) * float(self.attempts), 2)

    def copy(self) -> QueryCostPlan:
        return QueryCostPlan(
            code=self.code,
            label=self.label,
            title=self.title,
            external_ref=self.external_ref,
            quantity=self.quantity,
            attempts=self.attempts,
            feature_name=self.feature_name,
            source=self.source,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_cost_plan(code: str, label: str) -> QueryCostPlan:
    """Starts a query cost plan in status draft."""
    return QueryCostPlan(
        code=code,
        label=label,
        title="",
        external_ref="",
        quantity=0,
        attempts=0,
        feature_name="",
        source="",
        model_id="",
        status=QueryCostPlanStatus.DRAFT,
    )


class QueryCostPlanRule(Protocol):
    """A rule a query cost plan must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostPlan) -> list[str]: ...


@dataclass
class QueryCostPlanAllowedTitleRule:
    allowed: list[str]

    def check(self, item: QueryCostPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class QueryCostPlanAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostPlan) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class QueryCostPlanRequiredTitleRule:
    message: str

    def check(self, item: QueryCostPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostPlanRequiredCodeRule:
    message: str

    def check(self, item: QueryCostPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostPlanRequiredLabelRule:
    message: str

    def check(self, item: QueryCostPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostPlanValidator:
    """Runs every rule of a query cost plan."""

    rules: list[QueryCostPlanRule]

    def validate(self, item: QueryCostPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_plan_validator() -> QueryCostPlanValidator:
    return QueryCostPlanValidator(
        rules=[QueryCostPlanAllowedTitleRule(allowed=["capped"]), QueryCostPlanAttemptsRangeRule(min=120, max=1000), QueryCostPlanRequiredTitleRule(message="query cost plan needs a value"), QueryCostPlanRequiredCodeRule(message="query cost plan needs a value"), QueryCostPlanRequiredLabelRule(message="query cost plan needs a value")],
    )


@dataclass
class QueryCostPlanReport:
    """Totals of query cost plans by source."""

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


def build_query_cost_plan_report(title: str, items: list[QueryCostPlan], clock: Clock) -> QueryCostPlanReport:
    groups: dict[str, list[QueryCostPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return QueryCostPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_query_cost_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_query_cost_plan_code(code: str) -> str:
    """Puts a query cost plan code in its canonical QCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCP-"):
        return clean
    return f"QCP-{clean.replace(' ', '-')}"
