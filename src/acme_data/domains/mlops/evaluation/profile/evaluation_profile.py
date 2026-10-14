"""Evaluation profiles: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.assignment.evaluation_digest import EvaluationDigest
from acme_data.domains.mlops.evaluation.assignment.rolling_evaluation_policy import (
    normalize_rolling_evaluation_policy_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class EvaluationProfileStatus(StrEnum):
    """Where a evaluation profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class EvaluationProfile:
    """One evaluation profile, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    feature_name: str
    ceiling: float
    discount: float
    description: str
    null_ratio: float
    status: EvaluationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: EvaluationProfileStatus) -> bool:
        match self.status:
            case EvaluationProfileStatus.OPEN:
                match next_:
                    case EvaluationProfileStatus.IN_REVIEW | EvaluationProfileStatus.RESOLVED:
                        return True
                return False
            case EvaluationProfileStatus.IN_REVIEW:
                return next_ == EvaluationProfileStatus.RESOLVED
            case EvaluationProfileStatus.RESOLVED:
                match next_:
                    case EvaluationProfileStatus.REOPENED | EvaluationProfileStatus.ARCHIVED:
                        return True
                return False
            case EvaluationProfileStatus.REOPENED:
                return next_ == EvaluationProfileStatus.ARCHIVED
        return False

    def move_to(self, next_: EvaluationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'evaluation profile'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.null_ratio * self.discount, 2)

    def copy(self) -> EvaluationProfile:
        return EvaluationProfile(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            feature_name=self.feature_name,
            ceiling=self.ceiling,
            discount=self.discount,
            description=self.description,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_evaluation_profile(code: str, title: str) -> EvaluationProfile:
    """Starts a evaluation profile in status open."""
    return EvaluationProfile(
        code=code,
        title=title,
        attributes={},
        feature_name="",
        ceiling=0.0,
        discount=0.0,
        description="",
        null_ratio=0.0,
        status=EvaluationProfileStatus.OPEN,
    )


class EvaluationProfileRule(Protocol):
    """A rule a evaluation profile must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationProfile) -> list[str]: ...


@dataclass
class EvaluationProfileRequiredDescriptionRule:
    message: str

    def check(self, item: EvaluationProfile) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationProfileRequiredCodeRule:
    message: str

    def check(self, item: EvaluationProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationProfileRequiredFeatureNameRule:
    message: str

    def check(self, item: EvaluationProfile) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationProfileAllowedTitleRule:
    allowed: list[str]

    def check(self, item: EvaluationProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class EvaluationProfileNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationProfile) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationProfileValidator:
    """Runs every rule of a evaluation profile."""

    rules: list[EvaluationProfileRule]

    def validate(self, item: EvaluationProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_profile_validator() -> EvaluationProfileValidator:
    return EvaluationProfileValidator(
        rules=[EvaluationProfileRequiredDescriptionRule(message="evaluation profile needs this field"), EvaluationProfileRequiredCodeRule(message="evaluation profile needs an entry"), EvaluationProfileRequiredFeatureNameRule(message="evaluation profile needs a value"), EvaluationProfileAllowedTitleRule(allowed=["fallback"]), EvaluationProfileNullRatioRangeRule(min=1.1, max=4463.0)],
    )


@dataclass
class EvaluationProfileView:
    """How screens and exports show a evaluation profile."""

    code_text: str
    title: str
    feature_name: str
    ceiling: str
    discount_text: str
    description: str
    null_ratio_text: str
    status_label: str


def to_evaluation_profile_view(item: EvaluationProfile) -> EvaluationProfileView:
    return EvaluationProfileView(
        code_text=item.code,
        title=truncate(item.title, 120),
        feature_name=item.feature_name,
        ceiling=format(item.ceiling, ".2f"),
        discount_text=format(item.discount, ".2f"),
        description=truncate(item.description, 40),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_profile_views(items: list[EvaluationProfile]) -> list[EvaluationProfileView]:
    views: list[EvaluationProfileView] = []
    for item in items:
        views.append(to_evaluation_profile_view(item))
    return views


def sum_evaluation_profile_view(view: EvaluationProfileView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_discount = float(view.discount_text)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_ceiling + parsed_discount + parsed_null_ratio


@dataclass
class EvaluationProfileReport:
    """Totals of evaluation profiles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_evaluation_profile_report(
    title: str,
    items: list[EvaluationProfile],
    clock: Clock,
) -> EvaluationProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_evaluation_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def evaluation_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_evaluation_profile_code(code: str) -> str:
    """Puts a evaluation profile code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def summarize_evaluation_digests_for_profile(items: list[EvaluationDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_evaluation_profiles_from_digest(items: list[EvaluationDigest]) -> list[EvaluationProfile]:
    out: list[EvaluationProfile] = []
    for item in items:
        derived = new_evaluation_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_evaluation_profile(item: EvaluationProfile) -> str:
    return normalize_rolling_evaluation_policy_code(item.code)
