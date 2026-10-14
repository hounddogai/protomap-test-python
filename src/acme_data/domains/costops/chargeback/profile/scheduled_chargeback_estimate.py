"""Scheduled chargeback estimates: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.exception.global_budget_exception import GlobalBudgetException
from acme_data.domains.costops.budget.exception.rolling_budget_variance import rolling_budget_variance_weight
from acme_data.domains.costops.storage_tier.adjustment.global_storage_tier_mapping import (
    global_storage_tier_mapping_weight,
)
from acme_data.domains.costops.storage_tier.adjustment.lenient_storage_tier_allocation import (
    LenientStorageTierAllocation,
)
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledChargebackEstimateStatus(StrEnum):
    """Where a scheduled chargeback estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledChargebackEstimate:
    """A scheduled chargeback estimate as the chargeback team keeps it."""

    code: str
    title: str
    name: str
    quantity: int
    unit: str
    dataset_id: str
    visible: bool
    currency: str
    summary: str
    status: ScheduledChargebackEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledChargebackEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledChargebackEstimateStatus) -> bool:
        match self.status:
            case ScheduledChargebackEstimateStatus.NEW:
                match next_:
                    case ScheduledChargebackEstimateStatus.QUEUED | ScheduledChargebackEstimateStatus.FAILED:
                        return True
                return False
            case ScheduledChargebackEstimateStatus.QUEUED:
                match next_:
                    case ScheduledChargebackEstimateStatus.DONE | ScheduledChargebackEstimateStatus.FAILED:
                        return True
                return False
            case ScheduledChargebackEstimateStatus.RUNNING:
                return next_ == ScheduledChargebackEstimateStatus.DONE
            case ScheduledChargebackEstimateStatus.DONE:
                match next_:
                    case ScheduledChargebackEstimateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledChargebackEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled chargeback estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled chargeback estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ScheduledChargebackEstimate:
        return ScheduledChargebackEstimate(
            code=self.code,
            title=self.title,
            name=self.name,
            quantity=self.quantity,
            unit=self.unit,
            dataset_id=self.dataset_id,
            visible=self.visible,
            currency=self.currency,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_chargeback_estimate(code: str, title: str) -> ScheduledChargebackEstimate:
    """Starts a scheduled chargeback estimate in status new."""
    return ScheduledChargebackEstimate(
        code=code,
        title=title,
        name="",
        quantity=0,
        unit="",
        dataset_id="",
        visible=False,
        currency="",
        summary="",
        status=ScheduledChargebackEstimateStatus.NEW,
    )


class ScheduledChargebackEstimateRule(Protocol):
    """A rule a scheduled chargeback estimate must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledChargebackEstimate) -> list[str]: ...


@dataclass
class ScheduledChargebackEstimateRequiredNameRule:
    message: str

    def check(self, item: ScheduledChargebackEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackEstimateTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledChargebackEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledChargebackEstimateQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledChargebackEstimate) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ScheduledChargebackEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledChargebackEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledChargebackEstimateRequiredTitleRule:
    message: str

    def check(self, item: ScheduledChargebackEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackEstimateRequiredUnitRule:
    message: str

    def check(self, item: ScheduledChargebackEstimate) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackEstimateValidator:
    """Runs every rule of a scheduled chargeback estimate."""

    rules: list[ScheduledChargebackEstimateRule]

    def validate(self, item: ScheduledChargebackEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledChargebackEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledChargebackEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_chargeback_estimate_validator() -> ScheduledChargebackEstimateValidator:
    return ScheduledChargebackEstimateValidator(
        rules=[ScheduledChargebackEstimateRequiredNameRule(message="scheduled chargeback estimate needs this field"), ScheduledChargebackEstimateTitleLengthRule(max_length=3600), ScheduledChargebackEstimateQuantityRangeRule(min=64, max=1000), ScheduledChargebackEstimateCodePrefixRule(prefix="OPS"), ScheduledChargebackEstimateRequiredTitleRule(message="scheduled chargeback estimate needs a value"), ScheduledChargebackEstimateRequiredUnitRule(message="scheduled chargeback estimate needs a value")],
    )


@dataclass
class ScheduledChargebackEstimateView:
    """How screens and exports show a scheduled chargeback estimate."""

    code: str
    title_text: str
    name_text: str
    quantity: str
    unit: str
    dataset_id_text: str
    visible: str
    currency: str
    summary: str
    status_label: str


def to_scheduled_chargeback_estimate_view(item: ScheduledChargebackEstimate) -> ScheduledChargebackEstimateView:
    return ScheduledChargebackEstimateView(
        code=item.code,
        title_text=item.title,
        name_text=item.name,
        quantity=str(item.quantity),
        unit=item.unit,
        dataset_id_text=truncate(item.dataset_id, 80),
        visible=f"{item.visible}",
        currency=item.currency,
        summary=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_chargeback_estimate_views(
    items: list[ScheduledChargebackEstimate],
) -> list[ScheduledChargebackEstimateView]:
    views: list[ScheduledChargebackEstimateView] = []
    for item in items:
        views.append(to_scheduled_chargeback_estimate_view(item))
    return views


def sum_scheduled_chargeback_estimate_view(view: ScheduledChargebackEstimateView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def scheduled_chargeback_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_scheduled_chargeback_estimate(score: float) -> str:
    """Names the band a scheduled chargeback estimate score falls in."""
    if score < 77.7:
        return "critical"
    if score < 78.5:
        return "watch"
    if score < 86.5:
        return "ok"
    return "low"


def scheduled_chargeback_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_storage_tier_allocations_for_estimate(
    items: list[LenientStorageTierAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_scheduled_chargeback_estimates_from_allocation(
    items: list[LenientStorageTierAllocation],
) -> list[ScheduledChargebackEstimate]:
    out: list[ScheduledChargebackEstimate] = []
    for item in items:
        derived = new_scheduled_chargeback_estimate(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_scheduled_chargeback_estimate(item: ScheduledChargebackEstimate) -> float:
    return global_storage_tier_mapping_weight(2, True)


def summarize_global_budget_exceptions_for_estimate(items: list[GlobalBudgetException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_chargeback_estimates_from_exception(
    items: list[GlobalBudgetException],
) -> list[ScheduledChargebackEstimate]:
    out: list[ScheduledChargebackEstimate] = []
    for item in items:
        derived = new_scheduled_chargeback_estimate(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_scheduled_chargeback_estimate(item: ScheduledChargebackEstimate) -> float:
    return rolling_budget_variance_weight(9, True)
