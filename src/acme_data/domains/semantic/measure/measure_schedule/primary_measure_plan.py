"""Primary measure plans: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.request.regional_query_plan_batch import (
    RegionalQueryPlanBatch,
    classify_regional_query_plan_batch,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryMeasurePlanStatus(StrEnum):
    """Where a primary measure plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryMeasurePlan:
    """A primary measure plan. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    limit: int
    ratio: float
    quantity: int
    status: PrimaryMeasurePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMeasurePlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMeasurePlanStatus) -> bool:
        match self.status:
            case PrimaryMeasurePlanStatus.DRAFT:
                match next_:
                    case PrimaryMeasurePlanStatus.PENDING | PrimaryMeasurePlanStatus.CLOSED:
                        return True
                return False
            case PrimaryMeasurePlanStatus.PENDING:
                return next_ == PrimaryMeasurePlanStatus.ACTIVE or next_ == PrimaryMeasurePlanStatus.SUSPENDED
            case PrimaryMeasurePlanStatus.ACTIVE:
                match next_:
                    case PrimaryMeasurePlanStatus.CLOSED:
                        return True
                return False
            case PrimaryMeasurePlanStatus.SUSPENDED:
                match next_:
                    case PrimaryMeasurePlanStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMeasurePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary measure plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary measure plan'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.margin - self.ratio, 2)

    def copy(self) -> PrimaryMeasurePlan:
        return PrimaryMeasurePlan(
            code=self.code,
            name=self.name,
            margin=self.margin,
            limit=self.limit,
            ratio=self.ratio,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_measure_plan(code: str, name: str) -> PrimaryMeasurePlan:
    """Starts a primary measure plan in status draft."""
    return PrimaryMeasurePlan(
        code=code,
        name=name,
        margin=0.0,
        limit=0,
        ratio=0.0,
        quantity=0,
        status=PrimaryMeasurePlanStatus.DRAFT,
    )


class PrimaryMeasurePlanRule(Protocol):
    """A rule a primary measure plan must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryMeasurePlan) -> list[str]: ...


@dataclass
class PrimaryMeasurePlanRequiredNameRule:
    message: str

    def check(self, item: PrimaryMeasurePlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMeasurePlanQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryMeasurePlan) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryMeasurePlanLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryMeasurePlan) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMeasurePlanValidator:
    """Runs every rule of a primary measure plan."""

    rules: list[PrimaryMeasurePlanRule]

    def validate(self, item: PrimaryMeasurePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryMeasurePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryMeasurePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_measure_plan_validator() -> PrimaryMeasurePlanValidator:
    return PrimaryMeasurePlanValidator(
        rules=[PrimaryMeasurePlanRequiredNameRule(message="primary measure plan needs an entry"), PrimaryMeasurePlanQuantityRangeRule(min=80, max=1000), PrimaryMeasurePlanLimitRangeRule(min=120, max=86400)],
    )


@dataclass
class PrimaryMeasurePlanView:
    """How screens and exports show a primary measure plan."""

    code: str
    name_text: str
    margin_text: str
    limit: str
    ratio_text: str
    quantity: str
    status_label: str


def to_primary_measure_plan_view(item: PrimaryMeasurePlan) -> PrimaryMeasurePlanView:
    return PrimaryMeasurePlanView(
        code=item.code,
        name_text=item.name,
        margin_text=format(item.margin, ".2f"),
        limit=str(item.limit),
        ratio_text=format(item.ratio, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_primary_measure_plan_views(items: list[PrimaryMeasurePlan]) -> list[PrimaryMeasurePlanView]:
    views: list[PrimaryMeasurePlanView] = []
    for item in items:
        views.append(to_primary_measure_plan_view(item))
    return views


def sum_primary_measure_plan_view(view: PrimaryMeasurePlanView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_limit = int(view.limit)
    parsed_ratio = float(view.ratio_text)
    return parsed_margin + float(parsed_limit) + parsed_ratio


@dataclass
class PrimaryMeasurePlanReport:
    """Totals of primary measure plans by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_primary_measure_plan_report(
    title: str,
    items: list[PrimaryMeasurePlan],
    clock: Clock,
) -> PrimaryMeasurePlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryMeasurePlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_measure_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-measure-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_measure_plan_code(code: str) -> str:
    """Puts a primary measure plan code in its canonical PMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMP-"):
        return clean
    return f"PMP-{clean.replace(' ', '-')}"


def classify_primary_measure_plan(score: float) -> str:
    """Names the band a primary measure plan score falls in."""
    if score < 72.2:
        return "elevated"
    if score < 91.9:
        return "medium"
    return "low"


def summarize_regional_query_plan_batches_for_plan(items: list[RegionalQueryPlanBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_primary_measure_plans_from_batch(items: list[RegionalQueryPlanBatch]) -> list[PrimaryMeasurePlan]:
    out: list[PrimaryMeasurePlan] = []
    for item in items:
        derived = new_primary_measure_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_primary_measure_plan(item: PrimaryMeasurePlan) -> str:
    return classify_regional_query_plan_batch(item.weighted_load())
