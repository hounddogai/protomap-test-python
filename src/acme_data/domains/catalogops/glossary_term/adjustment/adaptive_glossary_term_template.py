"""Adaptive glossary term templates: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_checkpoint.legacy_domain_forecast import (
    classify_legacy_domain_forecast,
)
from acme_data.domains.catalogops.domain.domain_checkpoint.weighted_domain_checkpoint import (
    WeightedDomainCheckpoint,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveGlossaryTermTemplateStatus(StrEnum):
    """Where a adaptive glossary term template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveGlossaryTermTemplate:
    """A adaptive glossary term template. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    segment: str
    source: str
    quantity: int
    status: AdaptiveGlossaryTermTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGlossaryTermTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGlossaryTermTemplateStatus) -> bool:
        match self.status:
            case AdaptiveGlossaryTermTemplateStatus.PROPOSED:
                return next_ == AdaptiveGlossaryTermTemplateStatus.REJECTED or next_ == AdaptiveGlossaryTermTemplateStatus.WITHDRAWN
            case AdaptiveGlossaryTermTemplateStatus.APPROVED:
                match next_:
                    case AdaptiveGlossaryTermTemplateStatus.REJECTED | AdaptiveGlossaryTermTemplateStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveGlossaryTermTemplateStatus.REJECTED:
                match next_:
                    case AdaptiveGlossaryTermTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveGlossaryTermTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive glossary term template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveGlossaryTermTemplate:
        return AdaptiveGlossaryTermTemplate(
            code=self.code,
            label=self.label,
            notes=self.notes,
            segment=self.segment,
            source=self.source,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_glossary_term_template(code: str, label: str) -> AdaptiveGlossaryTermTemplate:
    """Starts a adaptive glossary term template in status proposed."""
    return AdaptiveGlossaryTermTemplate(
        code=code,
        label=label,
        notes="",
        segment="",
        source="",
        quantity=0,
        status=AdaptiveGlossaryTermTemplateStatus.PROPOSED,
    )


class AdaptiveGlossaryTermTemplateRule(Protocol):
    """A rule a adaptive glossary term template must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGlossaryTermTemplate) -> list[str]: ...


@dataclass
class AdaptiveGlossaryTermTemplateRequiredSegmentRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermTemplate) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermTemplateSegmentLengthRule:
    max_length: int

    def check(self, item: AdaptiveGlossaryTermTemplate) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveGlossaryTermTemplateRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveGlossaryTermTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGlossaryTermTemplateValidator:
    """Runs every rule of a adaptive glossary term template."""

    rules: list[AdaptiveGlossaryTermTemplateRule]

    def validate(self, item: AdaptiveGlossaryTermTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveGlossaryTermTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGlossaryTermTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_glossary_term_template_validator() -> AdaptiveGlossaryTermTemplateValidator:
    return AdaptiveGlossaryTermTemplateValidator(
        rules=[AdaptiveGlossaryTermTemplateRequiredSegmentRule(message="adaptive glossary term template needs an entry"), AdaptiveGlossaryTermTemplateSegmentLengthRule(max_length=255), AdaptiveGlossaryTermTemplateRequiredCodeRule(message="adaptive glossary term template needs this field")],
    )


@dataclass
class AdaptiveGlossaryTermTemplateView:
    """How screens and exports show a adaptive glossary term template."""

    code: str
    label_text: str
    notes: str
    segment: str
    source: str
    quantity: str
    status_label: str


def to_adaptive_glossary_term_template_view(item: AdaptiveGlossaryTermTemplate) -> AdaptiveGlossaryTermTemplateView:
    return AdaptiveGlossaryTermTemplateView(
        code=truncate(item.code, 40),
        label_text=item.label,
        notes=item.notes,
        segment=item.segment,
        source=item.source,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_glossary_term_template_views(
    items: list[AdaptiveGlossaryTermTemplate],
) -> list[AdaptiveGlossaryTermTemplateView]:
    views: list[AdaptiveGlossaryTermTemplateView] = []
    for item in items:
        views.append(to_adaptive_glossary_term_template_view(item))
    return views


def sum_adaptive_glossary_term_template_view(view: AdaptiveGlossaryTermTemplateView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def adaptive_glossary_term_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def adaptive_glossary_term_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8012.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8012.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_domain_checkpoints_for_template(items: list[WeightedDomainCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_adaptive_glossary_term_templates_from_checkpoint(
    items: list[WeightedDomainCheckpoint],
) -> list[AdaptiveGlossaryTermTemplate]:
    out: list[AdaptiveGlossaryTermTemplate] = []
    for item in items:
        derived = new_adaptive_glossary_term_template(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_adaptive_glossary_term_template(item: AdaptiveGlossaryTermTemplate) -> str:
    return classify_legacy_domain_forecast(item.measured_value())
