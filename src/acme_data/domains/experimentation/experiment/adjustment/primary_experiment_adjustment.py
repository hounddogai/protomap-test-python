"""Primary experiment adjustments: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.record_item.batched_metric_record import batched_metric_record_bucket
from acme_data.domains.experimentation.metric.record_item.metric_profile import MetricProfile
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryExperimentAdjustmentStatus(StrEnum):
    """Where a primary experiment adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryExperimentAdjustment:
    """A primary experiment adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    locale: str
    weight: float
    notes: str
    attributes: dict[str, str]
    amount: float
    name: str
    status: PrimaryExperimentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExperimentAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExperimentAdjustmentStatus) -> bool:
        match self.status:
            case PrimaryExperimentAdjustmentStatus.IDLE:
                return next_ == PrimaryExperimentAdjustmentStatus.WARMING or next_ == PrimaryExperimentAdjustmentStatus.READY
            case PrimaryExperimentAdjustmentStatus.WARMING:
                return next_ == PrimaryExperimentAdjustmentStatus.DRAINING
            case PrimaryExperimentAdjustmentStatus.READY:
                match next_:
                    case PrimaryExperimentAdjustmentStatus.DRAINING | PrimaryExperimentAdjustmentStatus.STOPPED:
                        return True
                return False
            case PrimaryExperimentAdjustmentStatus.DRAINING:
                return next_ == PrimaryExperimentAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryExperimentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary experiment adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.weight + self.amount, 2)

    def copy(self) -> PrimaryExperimentAdjustment:
        return PrimaryExperimentAdjustment(
            code=self.code,
            title=self.title,
            locale=self.locale,
            weight=self.weight,
            notes=self.notes,
            attributes=self.attributes,
            amount=self.amount,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_experiment_adjustment(code: str, title: str) -> PrimaryExperimentAdjustment:
    """Starts a primary experiment adjustment in status idle."""
    return PrimaryExperimentAdjustment(
        code=code,
        title=title,
        locale="",
        weight=0.0,
        notes="",
        attributes={},
        amount=0.0,
        name="",
        status=PrimaryExperimentAdjustmentStatus.IDLE,
    )


class PrimaryExperimentAdjustmentRule(Protocol):
    """A rule a primary experiment adjustment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExperimentAdjustment) -> list[str]: ...


@dataclass
class PrimaryExperimentAdjustmentLocaleLengthRule:
    max_length: int

    def check(self, item: PrimaryExperimentAdjustment) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExperimentAdjustmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryExperimentAdjustment) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class PrimaryExperimentAdjustmentNotesLengthRule:
    max_length: int

    def check(self, item: PrimaryExperimentAdjustment) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExperimentAdjustmentValidator:
    """Runs every rule of a primary experiment adjustment."""

    rules: list[PrimaryExperimentAdjustmentRule]

    def validate(self, item: PrimaryExperimentAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryExperimentAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExperimentAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_experiment_adjustment_validator() -> PrimaryExperimentAdjustmentValidator:
    return PrimaryExperimentAdjustmentValidator(
        rules=[PrimaryExperimentAdjustmentLocaleLengthRule(max_length=80), PrimaryExperimentAdjustmentAmountRangeRule(min=0.1, max=4163.7), PrimaryExperimentAdjustmentNotesLengthRule(max_length=32)],
    )


@dataclass
class PrimaryExperimentAdjustmentView:
    """How screens and exports show a primary experiment adjustment."""

    code_text: str
    title_text: str
    locale: str
    weight: str
    notes: str
    amount: str
    name_text: str
    status_label: str


def to_primary_experiment_adjustment_view(item: PrimaryExperimentAdjustment) -> PrimaryExperimentAdjustmentView:
    return PrimaryExperimentAdjustmentView(
        code_text=item.code,
        title_text=item.title,
        locale=item.locale,
        weight=format(item.weight, ".2f"),
        notes=item.notes,
        amount=format(item.amount, ".2f"),
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_primary_experiment_adjustment_views(
    items: list[PrimaryExperimentAdjustment],
) -> list[PrimaryExperimentAdjustmentView]:
    views: list[PrimaryExperimentAdjustmentView] = []
    for item in items:
        views.append(to_primary_experiment_adjustment_view(item))
    return views


def sum_primary_experiment_adjustment_view(view: PrimaryExperimentAdjustmentView) -> float:
    parsed_weight = float(view.weight)
    parsed_amount = float(view.amount)
    return parsed_weight + parsed_amount


def primary_experiment_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def primary_experiment_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9159.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9159.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_experiment_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-experiment-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_metric_profiles_for_adjustment(items: list[MetricProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_primary_experiment_adjustments_from_profile(
    items: list[MetricProfile],
) -> list[PrimaryExperimentAdjustment]:
    out: list[PrimaryExperimentAdjustment] = []
    for item in items:
        derived = new_primary_experiment_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_primary_experiment_adjustment(item: PrimaryExperimentAdjustment) -> str:
    return batched_metric_record_bucket(item.adjusted_total())
