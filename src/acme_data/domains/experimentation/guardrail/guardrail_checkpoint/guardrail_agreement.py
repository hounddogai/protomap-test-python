"""Guardrail agreements: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class GuardrailAgreementStatus(StrEnum):
    """Where a guardrail agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GuardrailAgreement:
    """One guardrail agreement, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    category: str
    unit: str
    accuracy: float
    status: GuardrailAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GuardrailAgreementStatus) -> bool:
        match self.status:
            case GuardrailAgreementStatus.OPEN:
                return next_ == GuardrailAgreementStatus.RESOLVED
            case GuardrailAgreementStatus.IN_REVIEW:
                match next_:
                    case GuardrailAgreementStatus.REOPENED:
                        return True
                return False
            case GuardrailAgreementStatus.RESOLVED:
                return next_ == GuardrailAgreementStatus.REOPENED or next_ == GuardrailAgreementStatus.ARCHIVED
            case GuardrailAgreementStatus.REOPENED:
                match next_:
                    case GuardrailAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'guardrail agreement'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.accuracy - self.maximum, 2)

    def copy(self) -> GuardrailAgreement:
        return GuardrailAgreement(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            category=self.category,
            unit=self.unit,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_guardrail_agreement(code: str, title: str) -> GuardrailAgreement:
    """Starts a guardrail agreement in status open."""
    return GuardrailAgreement(
        code=code,
        title=title,
        maximum=0.0,
        category="",
        unit="",
        accuracy=0.0,
        status=GuardrailAgreementStatus.OPEN,
    )


class GuardrailAgreementRule(Protocol):
    """A rule a guardrail agreement must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailAgreement) -> list[str]: ...


@dataclass
class GuardrailAgreementCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailAgreementCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailAgreementAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GuardrailAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class GuardrailAgreementAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailAgreement) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailAgreementValidator:
    """Runs every rule of a guardrail agreement."""

    rules: list[GuardrailAgreementRule]

    def validate(self, item: GuardrailAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_agreement_validator() -> GuardrailAgreementValidator:
    return GuardrailAgreementValidator(
        rules=[GuardrailAgreementCodePrefixRule(prefix="REF"), GuardrailAgreementCodeLengthRule(max_length=80), GuardrailAgreementAllowedTitleRule(allowed=[]), GuardrailAgreementAccuracyRangeRule(min=6.3, max=4755.3)],
    )


@dataclass
class GuardrailAgreementView:
    """How screens and exports show a guardrail agreement."""

    code: str
    title_text: str
    maximum: str
    category: str
    unit: str
    accuracy: str
    status_label: str


def to_guardrail_agreement_view(item: GuardrailAgreement) -> GuardrailAgreementView:
    return GuardrailAgreementView(
        code=item.code,
        title_text=item.title,
        maximum=format(item.maximum, ".2f"),
        category=item.category,
        unit=truncate(item.unit, 120),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_agreement_views(items: list[GuardrailAgreement]) -> list[GuardrailAgreementView]:
    views: list[GuardrailAgreementView] = []
    for item in items:
        views.append(to_guardrail_agreement_view(item))
    return views


def sum_guardrail_agreement_view(view: GuardrailAgreementView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_accuracy = float(view.accuracy)
    return parsed_maximum + parsed_accuracy


def merge_guardrail_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
