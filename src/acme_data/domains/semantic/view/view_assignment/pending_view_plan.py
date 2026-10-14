"""Pending view plans: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.audit.batched_measure_claim import classify_batched_measure_claim
from acme_data.domains.semantic.measure.audit.legacy_measure_audit import LegacyMeasureAudit
from acme_data.domains.semantic.query_plan.budget.pending_query_plan_reservation import (
    PendingQueryPlanReservation,
    classify_pending_query_plan_reservation,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingViewPlanStatus(StrEnum):
    """Where a pending view plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingViewPlan:
    """A pending view plan as the view team keeps it."""

    code: str
    title: str
    schema_version: int
    approved: bool
    tags: list[str]
    sample_rate: float
    maximum: float
    currency: str
    status: PendingViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingViewPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingViewPlanStatus) -> bool:
        match self.status:
            case PendingViewPlanStatus.CREATED:
                return next_ == PendingViewPlanStatus.VALIDATED or next_ == PendingViewPlanStatus.RETIRED
            case PendingViewPlanStatus.VALIDATED:
                return next_ == PendingViewPlanStatus.PUBLISHED or next_ == PendingViewPlanStatus.RETIRED
            case PendingViewPlanStatus.PUBLISHED:
                return next_ == PendingViewPlanStatus.RETIRED
        return False

    def move_to(self, next_: PendingViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'pending view plan'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(self.sample_rate - self.maximum, 2)

    def copy(self) -> PendingViewPlan:
        return PendingViewPlan(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            approved=self.approved,
            tags=self.tags,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_view_plan(code: str, title: str) -> PendingViewPlan:
    """Starts a pending view plan in status created."""
    return PendingViewPlan(
        code=code,
        title=title,
        schema_version=0,
        approved=False,
        tags=[],
        sample_rate=0.0,
        maximum=0.0,
        currency="",
        status=PendingViewPlanStatus.CREATED,
    )


class PendingViewPlanRule(Protocol):
    """A rule a pending view plan must pass. Check returns its problems, or none."""

    def check(self, item: PendingViewPlan) -> list[str]: ...


@dataclass
class PendingViewPlanRequiredCodeRule:
    message: str

    def check(self, item: PendingViewPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingViewPlanTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PendingViewPlan) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PendingViewPlanRequiredCurrencyRule:
    message: str

    def check(self, item: PendingViewPlan) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingViewPlanValidator:
    """Runs every rule of a pending view plan."""

    rules: list[PendingViewPlanRule]

    def validate(self, item: PendingViewPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingViewPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingViewPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_view_plan_validator() -> PendingViewPlanValidator:
    return PendingViewPlanValidator(
        rules=[PendingViewPlanRequiredCodeRule(message="pending view plan needs a value"), PendingViewPlanTagsLimitRule(max_count=32, banned=["tiered"]), PendingViewPlanRequiredCurrencyRule(message="pending view plan needs a value")],
    )


class PendingViewPlanFactor(Protocol):
    """One step of the pending view plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingViewPlan, value: float) -> float: ...


@dataclass
class RoundingPendingViewPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingViewPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPendingViewPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingViewPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingViewPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingViewPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingViewPlanEngine:
    """Runs the pending view plan steps in order and keeps a trace of each."""

    steps: list[PendingViewPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingViewPlan) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[PendingViewPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_view_plan_engine() -> PendingViewPlanEngine:
    return PendingViewPlanEngine(
        steps=[RoundingPendingViewPlanAdjuster(step=0.1), TieredPendingViewPlanAdjuster(bounds=[1321.0, 1531.0, 2534.0, 3453.0], rates=[1.12, 0.98, 1.09, 0.96]), MinimumPendingViewPlanAdjuster(minimum=24.1)],
        trace=[],
        floor=1.0,
        ceiling=34781.3,
    )


@dataclass
class PendingViewPlanView:
    """How screens and exports show a pending view plan."""

    code: str
    title_text: str
    schema_version: str
    approved: str
    sample_rate_text: str
    maximum: str
    currency: str
    status_label: str


def to_pending_view_plan_view(item: PendingViewPlan) -> PendingViewPlanView:
    return PendingViewPlanView(
        code=item.code,
        title_text=item.title,
        schema_version=str(item.schema_version),
        approved=f"{item.approved}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        maximum=format(item.maximum, ".2f"),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_pending_view_plan_views(items: list[PendingViewPlan]) -> list[PendingViewPlanView]:
    views: list[PendingViewPlanView] = []
    for item in items:
        views.append(to_pending_view_plan_view(item))
    return views


def sum_pending_view_plan_view(view: PendingViewPlanView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_maximum = float(view.maximum)
    return float(parsed_schema_version) + parsed_sample_rate + parsed_maximum


def normalize_pending_view_plan_code(code: str) -> str:
    """Puts a pending view plan code in its canonical PVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVP-"):
        return clean
    return f"PVP-{clean.replace(' ', '-')}"


def classify_pending_view_plan(score: float) -> str:
    """Names the band a pending view plan score falls in."""
    if score < 41.7:
        return "medium"
    if score < 60.9:
        return "critical"
    if score < 84.4:
        return "high"
    return "minimal"


def pending_view_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_pending_query_plan_reservations_for_plan(
    items: list[PendingQueryPlanReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_pending_view_plans_from_reservation(items: list[PendingQueryPlanReservation]) -> list[PendingViewPlan]:
    out: list[PendingViewPlan] = []
    for item in items:
        derived = new_pending_view_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_pending_view_plan(item: PendingViewPlan) -> str:
    return classify_pending_query_plan_reservation(item.adjusted_exposure())


def summarize_legacy_measure_audits_for_plan(items: list[LegacyMeasureAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_pending_view_plans_from_audit(items: list[LegacyMeasureAudit]) -> list[PendingViewPlan]:
    out: list[PendingViewPlan] = []
    for item in items:
        derived = new_pending_view_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_pending_view_plan(item: PendingViewPlan) -> str:
    return classify_batched_measure_claim(item.adjusted_exposure())
