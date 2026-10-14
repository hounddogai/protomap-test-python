"""Exposure cycles: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.experimentation.experiment.variance.experiment_group import ExperimentGroup
from acme_data.domains.experimentation.experiment.variance.manual_experiment_rule import (
    manual_experiment_rule_bucket,
)
from acme_data.domains.experimentation.exposure.exposure_draft.exposure_tier import (
    ExposureTier,
    exposure_tier_weight,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ExposureCycleStatus(StrEnum):
    """Where a exposure cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExposureCycle:
    """One exposure cycle, with what the planners need to act on it."""

    code: str
    title: str
    visible: bool
    amount: float
    country: str
    partition: str
    accuracy: float
    checksum: str
    status: ExposureCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExposureCycleStatus) -> bool:
        match self.status:
            case ExposureCycleStatus.PROPOSED:
                match next_:
                    case ExposureCycleStatus.APPROVED | ExposureCycleStatus.REJECTED:
                        return True
                return False
            case ExposureCycleStatus.APPROVED:
                return next_ == ExposureCycleStatus.REJECTED or next_ == ExposureCycleStatus.WITHDRAWN
            case ExposureCycleStatus.REJECTED:
                return next_ == ExposureCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExposureCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(self.accuracy * self.amount, 2)

    def copy(self) -> ExposureCycle:
        return ExposureCycle(
            code=self.code,
            title=self.title,
            visible=self.visible,
            amount=self.amount,
            country=self.country,
            partition=self.partition,
            accuracy=self.accuracy,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_exposure_cycle(code: str, title: str) -> ExposureCycle:
    """Starts a exposure cycle in status proposed."""
    return ExposureCycle(
        code=code,
        title=title,
        visible=False,
        amount=0.0,
        country="",
        partition="",
        accuracy=0.0,
        checksum="",
        status=ExposureCycleStatus.PROPOSED,
    )


@dataclass
class ExposureCycleView:
    """How screens and exports show a exposure cycle."""

    code: str
    title: str
    visible: str
    amount: str
    country: str
    partition: str
    accuracy_text: str
    checksum: str
    status_label: str


def to_exposure_cycle_view(item: ExposureCycle) -> ExposureCycleView:
    return ExposureCycleView(
        code=item.code,
        title=item.title,
        visible=f"{item.visible}",
        amount=format(item.amount, ".2f"),
        country=truncate(item.country, 80),
        partition=item.partition,
        accuracy_text=format(item.accuracy, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_exposure_cycle_views(items: list[ExposureCycle]) -> list[ExposureCycleView]:
    views: list[ExposureCycleView] = []
    for item in items:
        views.append(to_exposure_cycle_view(item))
    return views


def sum_exposure_cycle_view(view: ExposureCycleView) -> float:
    parsed_amount = float(view.amount)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_amount + parsed_accuracy


def exposure_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45371.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45371.0:
            break
        spent += amount
        accepted += 1
    return accepted


def exposure_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_experiment_groups_for_cycle(items: list[ExperimentGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_exposure_cycles_from_group(items: list[ExperimentGroup]) -> list[ExposureCycle]:
    out: list[ExposureCycle] = []
    for item in items:
        derived = new_exposure_cycle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_exposure_cycle(item: ExposureCycle) -> str:
    return manual_experiment_rule_bucket(item.projected_value())


def summarize_exposure_tiers_for_cycle(items: list[ExposureTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_exposure_cycles_from_tier(items: list[ExposureTier]) -> list[ExposureCycle]:
    out: list[ExposureCycle] = []
    for item in items:
        derived = new_exposure_cycle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_exposure_cycle(item: ExposureCycle) -> float:
    return exposure_tier_weight(7, True)
