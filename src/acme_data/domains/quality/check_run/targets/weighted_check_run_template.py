"""Weighted check run templates: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedCheckRunTemplateStatus(StrEnum):
    """Where a weighted check run template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedCheckRunTemplate:
    """A weighted check run template. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    contact_email: str
    label: str
    ceiling: float
    quantity: int
    status: WeightedCheckRunTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCheckRunTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedCheckRunTemplateStatus) -> bool:
        match self.status:
            case WeightedCheckRunTemplateStatus.PLANNED:
                match next_:
                    case WeightedCheckRunTemplateStatus.COMPLETED:
                        return True
                return False
            case WeightedCheckRunTemplateStatus.SCHEDULED:
                match next_:
                    case WeightedCheckRunTemplateStatus.IN_PROGRESS | WeightedCheckRunTemplateStatus.COMPLETED:
                        return True
                return False
            case WeightedCheckRunTemplateStatus.IN_PROGRESS:
                return next_ == WeightedCheckRunTemplateStatus.COMPLETED or next_ == WeightedCheckRunTemplateStatus.CANCELLED
            case WeightedCheckRunTemplateStatus.COMPLETED:
                match next_:
                    case WeightedCheckRunTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCheckRunTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted check run template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.quantity) * self.ceiling, 2)

    def copy(self) -> WeightedCheckRunTemplate:
        return WeightedCheckRunTemplate(
            code=self.code,
            name=self.name,
            region=self.region,
            contact_email=self.contact_email,
            label=self.label,
            ceiling=self.ceiling,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_check_run_template(code: str, name: str) -> WeightedCheckRunTemplate:
    """Starts a weighted check run template in status planned."""
    return WeightedCheckRunTemplate(
        code=code,
        name=name,
        region="",
        contact_email="",
        label="",
        ceiling=0.0,
        quantity=0,
        status=WeightedCheckRunTemplateStatus.PLANNED,
    )


class WeightedCheckRunTemplateRule(Protocol):
    """A rule a weighted check run template must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCheckRunTemplate) -> list[str]: ...


@dataclass
class WeightedCheckRunTemplateRequiredRegionRule:
    message: str

    def check(self, item: WeightedCheckRunTemplate) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCheckRunTemplateCodePrefixRule:
    prefix: str

    def check(self, item: WeightedCheckRunTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedCheckRunTemplateCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WeightedCheckRunTemplate) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class WeightedCheckRunTemplateRequiredNameRule:
    message: str

    def check(self, item: WeightedCheckRunTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCheckRunTemplateRequiredContactEmailRule:
    message: str

    def check(self, item: WeightedCheckRunTemplate) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCheckRunTemplateQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCheckRunTemplate) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCheckRunTemplateValidator:
    """Runs every rule of a weighted check run template."""

    rules: list[WeightedCheckRunTemplateRule]

    def validate(self, item: WeightedCheckRunTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCheckRunTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCheckRunTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_check_run_template_validator() -> WeightedCheckRunTemplateValidator:
    return WeightedCheckRunTemplateValidator(
        rules=[WeightedCheckRunTemplateRequiredRegionRule(message="weighted check run template needs an entry"), WeightedCheckRunTemplateCodePrefixRule(prefix="Q"), WeightedCheckRunTemplateCeilingRangeRule(min=2.1, max=1161.5), WeightedCheckRunTemplateRequiredNameRule(message="weighted check run template needs a value"), WeightedCheckRunTemplateRequiredContactEmailRule(message="weighted check run template needs this field"), WeightedCheckRunTemplateQuantityRangeRule(min=120, max=255)],
    )


@dataclass
class WeightedCheckRunTemplateView:
    """How screens and exports show a weighted check run template."""

    code: str
    name: str
    region: str
    contact_email: str
    label: str
    ceiling: str
    quantity: str
    status_label: str


def to_weighted_check_run_template_view(item: WeightedCheckRunTemplate) -> WeightedCheckRunTemplateView:
    return WeightedCheckRunTemplateView(
        code=item.code,
        name=item.name,
        region=item.region,
        contact_email=item.contact_email,
        label=item.label,
        ceiling=format(item.ceiling, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_check_run_template_views(
    items: list[WeightedCheckRunTemplate],
) -> list[WeightedCheckRunTemplateView]:
    views: list[WeightedCheckRunTemplateView] = []
    for item in items:
        views.append(to_weighted_check_run_template_view(item))
    return views


def sum_weighted_check_run_template_view(view: WeightedCheckRunTemplateView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_quantity = int(view.quantity)
    return parsed_ceiling + float(parsed_quantity)


def weighted_check_run_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_check_run_template_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
