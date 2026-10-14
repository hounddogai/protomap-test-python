"""Default masking rule exceptions: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.notice.manual_retention_adjustment import (
    ManualRetentionAdjustment,
    classify_manual_retention_adjustment,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class DefaultMaskingRuleExceptionStatus(StrEnum):
    """Where a default masking rule exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultMaskingRuleException:
    """The record of a default masking rule exception and its current status."""

    code: str
    label: str
    margin: float
    country: str
    reviewer: str
    visible: bool
    source: str
    dataset_id: str
    phone: str
    contact_email: str
    status: DefaultMaskingRuleExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMaskingRuleExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultMaskingRuleExceptionStatus) -> bool:
        match self.status:
            case DefaultMaskingRuleExceptionStatus.CREATED:
                return next_ == DefaultMaskingRuleExceptionStatus.VALIDATED or next_ == DefaultMaskingRuleExceptionStatus.RETIRED
            case DefaultMaskingRuleExceptionStatus.VALIDATED:
                match next_:
                    case DefaultMaskingRuleExceptionStatus.PUBLISHED | DefaultMaskingRuleExceptionStatus.RETIRED:
                        return True
                return False
            case DefaultMaskingRuleExceptionStatus.PUBLISHED:
                return next_ == DefaultMaskingRuleExceptionStatus.RETIRED
        return False

    def move_to(self, next_: DefaultMaskingRuleExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default masking rule exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default masking rule exception'} {self.code}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> DefaultMaskingRuleException:
        return DefaultMaskingRuleException(
            code=self.code,
            label=self.label,
            margin=self.margin,
            country=self.country,
            reviewer=self.reviewer,
            visible=self.visible,
            source=self.source,
            dataset_id=self.dataset_id,
            phone=self.phone,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_masking_rule_exception(code: str, label: str) -> DefaultMaskingRuleException:
    """Starts a default masking rule exception in status created."""
    return DefaultMaskingRuleException(
        code=code,
        label=label,
        margin=0.0,
        country="",
        reviewer="",
        visible=False,
        source="",
        dataset_id="",
        phone="",
        contact_email="",
        status=DefaultMaskingRuleExceptionStatus.CREATED,
    )


class DefaultMaskingRuleExceptionRule(Protocol):
    """A rule a default masking rule exception must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMaskingRuleException) -> list[str]: ...


@dataclass
class DefaultMaskingRuleExceptionRequiredLabelRule:
    message: str

    def check(self, item: DefaultMaskingRuleException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMaskingRuleExceptionMarginRangeRule:
    min: float
    max: float

    def check(self, item: DefaultMaskingRuleException) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultMaskingRuleExceptionVisibleGuardRule:
    limit: float

    def check(self, item: DefaultMaskingRuleException) -> list[str]:
        if item.visible and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while visible"]
        return []


@dataclass
class DefaultMaskingRuleExceptionValidator:
    """Runs every rule of a default masking rule exception."""

    rules: list[DefaultMaskingRuleExceptionRule]

    def validate(self, item: DefaultMaskingRuleException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultMaskingRuleException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMaskingRuleException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_masking_rule_exception_validator() -> DefaultMaskingRuleExceptionValidator:
    return DefaultMaskingRuleExceptionValidator(
        rules=[DefaultMaskingRuleExceptionRequiredLabelRule(message="default masking rule exception needs this field"), DefaultMaskingRuleExceptionMarginRangeRule(min=6.7, max=2860.9), DefaultMaskingRuleExceptionVisibleGuardRule(limit=3.9)],
    )


@dataclass
class DefaultMaskingRuleExceptionView:
    """How screens and exports show a default masking rule exception."""

    code_text: str
    label_text: str
    margin_text: str
    country: str
    reviewer: str
    visible_text: str
    source: str
    dataset_id: str
    phone: str
    contact_email: str
    status_label: str


def to_default_masking_rule_exception_view(item: DefaultMaskingRuleException) -> DefaultMaskingRuleExceptionView:
    return DefaultMaskingRuleExceptionView(
        code_text=truncate(item.code, 80),
        label_text=truncate(item.label, 80),
        margin_text=format(item.margin, ".2f"),
        country=item.country,
        reviewer=truncate(item.reviewer, 40),
        visible_text=f"{item.visible}",
        source=item.source,
        dataset_id=truncate(item.dataset_id, 120),
        phone=item.phone,
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_default_masking_rule_exception_views(
    items: list[DefaultMaskingRuleException],
) -> list[DefaultMaskingRuleExceptionView]:
    views: list[DefaultMaskingRuleExceptionView] = []
    for item in items:
        views.append(to_default_masking_rule_exception_view(item))
    return views


def sum_default_masking_rule_exception_view(view: DefaultMaskingRuleExceptionView) -> float:
    parsed_margin = float(view.margin_text)
    return parsed_margin


def normalize_default_masking_rule_exception_code(code: str) -> str:
    """Puts a default masking rule exception code in its canonical DMRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DMRE-"):
        return clean
    return f"DMRE-{clean.replace(' ', '-')}"


def default_masking_rule_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_masking_rule_exception(score: float) -> str:
    """Names the band a default masking rule exception score falls in."""
    if score < 43.2:
        return "medium"
    if score < 80.4:
        return "ok"
    if score < 84.6:
        return "high"
    return "low"


def default_masking_rule_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_manual_retention_adjustments_for_exception(
    items: list[ManualRetentionAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_default_masking_rule_exceptions_from_adjustment(
    items: list[ManualRetentionAdjustment],
) -> list[DefaultMaskingRuleException]:
    out: list[DefaultMaskingRuleException] = []
    for item in items:
        derived = new_default_masking_rule_exception(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_default_masking_rule_exception(item: DefaultMaskingRuleException) -> str:
    return classify_manual_retention_adjustment(item.measured_value())
