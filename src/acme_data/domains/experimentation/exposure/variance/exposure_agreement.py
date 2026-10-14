"""Exposure agreements: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ExposureAgreementStatus(StrEnum):
    """Where a exposure agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExposureAgreement:
    """One exposure agreement, with what the planners need to act on it."""

    code: str
    name: str
    country: str
    currency: str
    title: str
    attributes: dict[str, str]
    budget: float
    quantity: int
    weight: float
    status: ExposureAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExposureAgreementStatus) -> bool:
        match self.status:
            case ExposureAgreementStatus.DRAFT:
                return next_ == ExposureAgreementStatus.SUSPENDED or next_ == ExposureAgreementStatus.CLOSED
            case ExposureAgreementStatus.PENDING:
                match next_:
                    case ExposureAgreementStatus.ACTIVE | ExposureAgreementStatus.CLOSED:
                        return True
                return False
            case ExposureAgreementStatus.ACTIVE:
                match next_:
                    case ExposureAgreementStatus.SUSPENDED | ExposureAgreementStatus.CLOSED:
                        return True
                return False
            case ExposureAgreementStatus.SUSPENDED:
                match next_:
                    case ExposureAgreementStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.quantity) - self.weight, 2)

    def copy(self) -> ExposureAgreement:
        return ExposureAgreement(
            code=self.code,
            name=self.name,
            country=self.country,
            currency=self.currency,
            title=self.title,
            attributes=self.attributes,
            budget=self.budget,
            quantity=self.quantity,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_exposure_agreement(code: str, name: str) -> ExposureAgreement:
    """Starts a exposure agreement in status draft."""
    return ExposureAgreement(
        code=code,
        name=name,
        country="",
        currency="",
        title="",
        attributes={},
        budget=0.0,
        quantity=0,
        weight=0.0,
        status=ExposureAgreementStatus.DRAFT,
    )


class ExposureAgreementRule(Protocol):
    """A rule a exposure agreement must pass. Check returns its problems, or none."""

    def check(self, item: ExposureAgreement) -> list[str]: ...


@dataclass
class ExposureAgreementRequiredNameRule:
    message: str

    def check(self, item: ExposureAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureAgreementWeightRangeRule:
    min: float
    max: float

    def check(self, item: ExposureAgreement) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ExposureAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureAgreementValidator:
    """Runs every rule of a exposure agreement."""

    rules: list[ExposureAgreementRule]

    def validate(self, item: ExposureAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_agreement_validator() -> ExposureAgreementValidator:
    return ExposureAgreementValidator(
        rules=[ExposureAgreementRequiredNameRule(message="exposure agreement needs this field"), ExposureAgreementWeightRangeRule(min=4.9, max=3534.3), ExposureAgreementCodePrefixRule(prefix="Q")],
    )


@dataclass
class ExposureAgreementView:
    """How screens and exports show a exposure agreement."""

    code: str
    name_text: str
    country: str
    currency: str
    title: str
    budget: str
    quantity: str
    weight: str
    status_label: str


def to_exposure_agreement_view(item: ExposureAgreement) -> ExposureAgreementView:
    return ExposureAgreementView(
        code=item.code,
        name_text=item.name,
        country=item.country,
        currency=truncate(item.currency, 40),
        title=item.title,
        budget=format(item.budget, ".2f"),
        quantity=str(item.quantity),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_agreement_views(items: list[ExposureAgreement]) -> list[ExposureAgreementView]:
    views: list[ExposureAgreementView] = []
    for item in items:
        views.append(to_exposure_agreement_view(item))
    return views


def sum_exposure_agreement_view(view: ExposureAgreementView) -> float:
    parsed_budget = float(view.budget)
    parsed_quantity = int(view.quantity)
    parsed_weight = float(view.weight)
    return parsed_budget + float(parsed_quantity) + parsed_weight


def exposure_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_exposure_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60501.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60501.0:
            break
        spent += amount
        accepted += 1
    return accepted


def exposure_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
