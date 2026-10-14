"""Dead letter templates: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_quota.adaptive_schema_review import AdaptiveSchemaReview
from acme_data.domains.streaming.schema.schema_quota.rolling_schema_bundle import (
    normalize_rolling_schema_bundle_code,
)
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeadLetterTemplateStatus(StrEnum):
    """Where a dead letter template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeadLetterTemplate:
    """A dead letter template. Its code is unique within a tenant."""

    code: str
    label: str
    floor_value: float
    model_id: str
    dataset_id: str
    weight: float
    status: DeadLetterTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterTemplateStatus) -> bool:
        match self.status:
            case DeadLetterTemplateStatus.DRAFT:
                match next_:
                    case DeadLetterTemplateStatus.ACTIVE | DeadLetterTemplateStatus.SUSPENDED:
                        return True
                return False
            case DeadLetterTemplateStatus.PENDING:
                match next_:
                    case DeadLetterTemplateStatus.SUSPENDED | DeadLetterTemplateStatus.CLOSED:
                        return True
                return False
            case DeadLetterTemplateStatus.ACTIVE:
                return next_ == DeadLetterTemplateStatus.SUSPENDED or next_ == DeadLetterTemplateStatus.CLOSED
            case DeadLetterTemplateStatus.SUSPENDED:
                match next_:
                    case DeadLetterTemplateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'dead letter template'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.floor_value - self.weight, 2)

    def copy(self) -> DeadLetterTemplate:
        return DeadLetterTemplate(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            model_id=self.model_id,
            dataset_id=self.dataset_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dead_letter_template(code: str, label: str) -> DeadLetterTemplate:
    """Starts a dead letter template in status draft."""
    return DeadLetterTemplate(
        code=code,
        label=label,
        floor_value=0.0,
        model_id="",
        dataset_id="",
        weight=0.0,
        status=DeadLetterTemplateStatus.DRAFT,
    )


class DeadLetterTemplateRule(Protocol):
    """A rule a dead letter template must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterTemplate) -> list[str]: ...


@dataclass
class DeadLetterTemplateModelIdLengthRule:
    max_length: int

    def check(self, item: DeadLetterTemplate) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterTemplateWeightRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterTemplate) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterTemplateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterTemplate) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterTemplateRequiredDatasetIdRule:
    message: str

    def check(self, item: DeadLetterTemplate) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterTemplateCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterTemplateValidator:
    """Runs every rule of a dead letter template."""

    rules: list[DeadLetterTemplateRule]

    def validate(self, item: DeadLetterTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_template_validator() -> DeadLetterTemplateValidator:
    return DeadLetterTemplateValidator(
        rules=[DeadLetterTemplateModelIdLengthRule(max_length=86400), DeadLetterTemplateWeightRangeRule(min=8.9, max=77.8), DeadLetterTemplateFloorValueRangeRule(min=1.7, max=4352.3), DeadLetterTemplateRequiredDatasetIdRule(message="dead letter template needs this field"), DeadLetterTemplateCodeLengthRule(max_length=3600)],
    )


def dead_letter_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10772.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10772.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dead_letter_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def dead_letter_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_schema_reviews_for_template(items: list[AdaptiveSchemaReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_dead_letter_templates_from_review(items: list[AdaptiveSchemaReview]) -> list[DeadLetterTemplate]:
    out: list[DeadLetterTemplate] = []
    for item in items:
        derived = new_dead_letter_template(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_dead_letter_template(item: DeadLetterTemplate) -> str:
    return normalize_rolling_schema_bundle_code(item.code)
