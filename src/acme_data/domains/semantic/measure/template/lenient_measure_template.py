"""Lenient measure templates: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rolling_path_baseline.weighted_join_path_proposal import (
    WeightedJoinPathProposal,
    weighted_join_path_proposal_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientMeasureTemplateStatus(StrEnum):
    """Where a lenient measure template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientMeasureTemplate:
    """One lenient measure template, with what the planners need to act on it."""

    code: str
    label: str
    feature_name: str
    locale: str
    phone: str
    score: float
    status: LenientMeasureTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMeasureTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientMeasureTemplateStatus) -> bool:
        match self.status:
            case LenientMeasureTemplateStatus.CREATED:
                match next_:
                    case LenientMeasureTemplateStatus.VALIDATED | LenientMeasureTemplateStatus.RETIRED:
                        return True
                return False
            case LenientMeasureTemplateStatus.VALIDATED:
                return next_ == LenientMeasureTemplateStatus.PUBLISHED or next_ == LenientMeasureTemplateStatus.RETIRED
            case LenientMeasureTemplateStatus.PUBLISHED:
                return next_ == LenientMeasureTemplateStatus.RETIRED
        return False

    def move_to(self, next_: LenientMeasureTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient measure template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LenientMeasureTemplate:
        return LenientMeasureTemplate(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            locale=self.locale,
            phone=self.phone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_measure_template(code: str, label: str) -> LenientMeasureTemplate:
    """Starts a lenient measure template in status created."""
    return LenientMeasureTemplate(
        code=code,
        label=label,
        feature_name="",
        locale="",
        phone="",
        score=0.0,
        status=LenientMeasureTemplateStatus.CREATED,
    )


class LenientMeasureTemplateRule(Protocol):
    """A rule a lenient measure template must pass. Check returns its problems, or none."""

    def check(self, item: LenientMeasureTemplate) -> list[str]: ...


@dataclass
class LenientMeasureTemplateCodePrefixRule:
    prefix: str

    def check(self, item: LenientMeasureTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientMeasureTemplateLocaleLengthRule:
    max_length: int

    def check(self, item: LenientMeasureTemplate) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureTemplateRequiredLocaleRule:
    message: str

    def check(self, item: LenientMeasureTemplate) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureTemplateFeatureNameLengthRule:
    max_length: int

    def check(self, item: LenientMeasureTemplate) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureTemplateRequiredFeatureNameRule:
    message: str

    def check(self, item: LenientMeasureTemplate) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureTemplateValidator:
    """Runs every rule of a lenient measure template."""

    rules: list[LenientMeasureTemplateRule]

    def validate(self, item: LenientMeasureTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientMeasureTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMeasureTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_measure_template_validator() -> LenientMeasureTemplateValidator:
    return LenientMeasureTemplateValidator(
        rules=[LenientMeasureTemplateCodePrefixRule(prefix="ACM"), LenientMeasureTemplateLocaleLengthRule(max_length=32), LenientMeasureTemplateRequiredLocaleRule(message="lenient measure template needs this field"), LenientMeasureTemplateFeatureNameLengthRule(max_length=32), LenientMeasureTemplateRequiredFeatureNameRule(message="lenient measure template needs a value")],
    )


@dataclass
class LenientMeasureTemplateView:
    """How screens and exports show a lenient measure template."""

    code: str
    label_text: str
    feature_name_text: str
    locale: str
    phone: str
    score: str
    status_label: str


def to_lenient_measure_template_view(item: LenientMeasureTemplate) -> LenientMeasureTemplateView:
    return LenientMeasureTemplateView(
        code=item.code,
        label_text=item.label,
        feature_name_text=item.feature_name,
        locale=item.locale,
        phone=item.phone,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_measure_template_views(items: list[LenientMeasureTemplate]) -> list[LenientMeasureTemplateView]:
    views: list[LenientMeasureTemplateView] = []
    for item in items:
        views.append(to_lenient_measure_template_view(item))
    return views


def sum_lenient_measure_template_view(view: LenientMeasureTemplateView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def normalize_lenient_measure_template_code(code: str) -> str:
    """Puts a lenient measure template code in its canonical LMT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMT-"):
        return clean
    return f"LMT-{clean.replace(' ', '-')}"


def lenient_measure_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_measure_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_measure_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-measure-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_join_path_proposals_for_template(items: list[WeightedJoinPathProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_lenient_measure_templates_from_proposal(
    items: list[WeightedJoinPathProposal],
) -> list[LenientMeasureTemplate]:
    out: list[LenientMeasureTemplate] = []
    for item in items:
        derived = new_lenient_measure_template(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_lenient_measure_template(item: LenientMeasureTemplate) -> float:
    return weighted_join_path_proposal_weight(5, True)
