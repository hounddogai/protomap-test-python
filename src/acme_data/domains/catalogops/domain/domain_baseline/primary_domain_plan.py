"""Primary domain plans: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.certification_batch.legacy_certification_batch import (
    classify_legacy_certification_batch,
)
from acme_data.domains.catalogops.certification.certification_batch.weighted_certification_adjustment import (
    WeightedCertificationAdjustment,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryDomainPlanStatus(StrEnum):
    """Where a primary domain plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryDomainPlan:
    """A primary domain plan. Its code is unique within a tenant."""

    code: str
    title: str
    cost: float
    batch_size: int
    summary: str
    unit: str
    score: float
    discount: float
    column: str
    name: str
    status: PrimaryDomainPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDomainPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryDomainPlanStatus) -> bool:
        match self.status:
            case PrimaryDomainPlanStatus.PROPOSED:
                match next_:
                    case PrimaryDomainPlanStatus.APPROVED | PrimaryDomainPlanStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryDomainPlanStatus.APPROVED:
                match next_:
                    case PrimaryDomainPlanStatus.REJECTED | PrimaryDomainPlanStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryDomainPlanStatus.REJECTED:
                return next_ == PrimaryDomainPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryDomainPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary domain plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary domain plan'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.batch_size) + self.score, 2)

    def copy(self) -> PrimaryDomainPlan:
        return PrimaryDomainPlan(
            code=self.code,
            title=self.title,
            cost=self.cost,
            batch_size=self.batch_size,
            summary=self.summary,
            unit=self.unit,
            score=self.score,
            discount=self.discount,
            column=self.column,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_domain_plan(code: str, title: str) -> PrimaryDomainPlan:
    """Starts a primary domain plan in status proposed."""
    return PrimaryDomainPlan(
        code=code,
        title=title,
        cost=0.0,
        batch_size=0,
        summary="",
        unit="",
        score=0.0,
        discount=0.0,
        column="",
        name="",
        status=PrimaryDomainPlanStatus.PROPOSED,
    )


class PrimaryDomainPlanFactor(Protocol):
    """One step of the primary domain plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDomainPlan, value: float) -> float: ...


@dataclass
class RoundingPrimaryDomainPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryDomainPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPrimaryDomainPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryDomainPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryDomainPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryDomainPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitPrimaryDomainPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PrimaryDomainPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryDomainPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryDomainPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryDomainPlanScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PrimaryDomainPlan, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PrimaryDomainPlanEngine:
    """Runs the primary domain plan steps in order and keeps a trace of each."""

    steps: list[PrimaryDomainPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryDomainPlan) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryDomainPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_domain_plan_engine(flags: Registry) -> PrimaryDomainPlanEngine:
    return PrimaryDomainPlanEngine(
        steps=[RoundingPrimaryDomainPlanAdjuster(step=0.5), PercentPrimaryDomainPlanAdjuster(percent=-24.0), CapPrimaryDomainPlanAdjuster(cap=12473.0), UnitPrimaryDomainPlanAdjuster(factors={"online": 1.35, "south": 1.21, "central": 1.35}), FlaggedPrimaryDomainPlanAdjuster(flags=flags, flag="primary-domain-plan-regional", percent=1.7), PrimaryDomainPlanScoreOffsetAdjuster(weight=0.02)],
        trace=[],
        floor=0.5,
        ceiling=26102.5,
    )


@dataclass
class PrimaryDomainPlanView:
    """How screens and exports show a primary domain plan."""

    code: str
    title_text: str
    cost: str
    batch_size_text: str
    summary: str
    unit: str
    score_text: str
    discount: str
    column: str
    name: str
    status_label: str


def to_primary_domain_plan_view(item: PrimaryDomainPlan) -> PrimaryDomainPlanView:
    return PrimaryDomainPlanView(
        code=item.code,
        title_text=truncate(item.title, 120),
        cost=format(item.cost, ".2f"),
        batch_size_text=str(item.batch_size),
        summary=item.summary,
        unit=item.unit,
        score_text=format(item.score, ".2f"),
        discount=format(item.discount, ".2f"),
        column=item.column,
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_primary_domain_plan_views(items: list[PrimaryDomainPlan]) -> list[PrimaryDomainPlanView]:
    views: list[PrimaryDomainPlanView] = []
    for item in items:
        views.append(to_primary_domain_plan_view(item))
    return views


def sum_primary_domain_plan_view(view: PrimaryDomainPlanView) -> float:
    parsed_cost = float(view.cost)
    parsed_batch_size = int(view.batch_size_text)
    parsed_score = float(view.score_text)
    return parsed_cost + float(parsed_batch_size) + parsed_score


def merge_primary_domain_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_domain_plan(score: float) -> str:
    """Names the band a primary domain plan score falls in."""
    if score < 26.8:
        return "critical"
    if score < 68.1:
        return "medium"
    return "low"


def primary_domain_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_weighted_certification_adjustments_for_plan(
    items: list[WeightedCertificationAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_primary_domain_plans_from_adjustment(
    items: list[WeightedCertificationAdjustment],
) -> list[PrimaryDomainPlan]:
    out: list[PrimaryDomainPlan] = []
    for item in items:
        derived = new_primary_domain_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_primary_domain_plan(item: PrimaryDomainPlan) -> str:
    return classify_legacy_certification_batch(item.projected_value())
