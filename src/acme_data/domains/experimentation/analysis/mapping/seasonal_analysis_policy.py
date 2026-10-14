"""Seasonal analysis policies: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalAnalysisPolicyStatus(StrEnum):
    """Where a seasonal analysis policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalAnalysisPolicy:
    """One seasonal analysis policy, with what the planners need to act on it."""

    code: str
    label: str
    ends_at: int
    name: str
    locale: str
    status: SeasonalAnalysisPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAnalysisPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAnalysisPolicyStatus) -> bool:
        match self.status:
            case SeasonalAnalysisPolicyStatus.CREATED:
                return next_ == SeasonalAnalysisPolicyStatus.RETIRED
            case SeasonalAnalysisPolicyStatus.VALIDATED:
                return next_ == SeasonalAnalysisPolicyStatus.RETIRED
            case SeasonalAnalysisPolicyStatus.PUBLISHED:
                match next_:
                    case SeasonalAnalysisPolicyStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalAnalysisPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal analysis policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> SeasonalAnalysisPolicy:
        return SeasonalAnalysisPolicy(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            name=self.name,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_analysis_policy(code: str, label: str) -> SeasonalAnalysisPolicy:
    """Starts a seasonal analysis policy in status created."""
    return SeasonalAnalysisPolicy(
        code=code,
        label=label,
        ends_at=0,
        name="",
        locale="",
        status=SeasonalAnalysisPolicyStatus.CREATED,
    )


class SeasonalAnalysisPolicyRule(Protocol):
    """A rule a seasonal analysis policy must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAnalysisPolicy) -> list[str]: ...


@dataclass
class SeasonalAnalysisPolicyRequiredNameRule:
    message: str

    def check(self, item: SeasonalAnalysisPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAnalysisPolicyLocaleLengthRule:
    max_length: int

    def check(self, item: SeasonalAnalysisPolicy) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAnalysisPolicyAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SeasonalAnalysisPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class SeasonalAnalysisPolicyValidator:
    """Runs every rule of a seasonal analysis policy."""

    rules: list[SeasonalAnalysisPolicyRule]

    def validate(self, item: SeasonalAnalysisPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalAnalysisPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAnalysisPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_analysis_policy_validator() -> SeasonalAnalysisPolicyValidator:
    return SeasonalAnalysisPolicyValidator(
        rules=[SeasonalAnalysisPolicyRequiredNameRule(message="seasonal analysis policy needs this field"), SeasonalAnalysisPolicyLocaleLengthRule(max_length=86400), SeasonalAnalysisPolicyAllowedLabelRule(allowed=["batched", "seasonal", "weighted"])],
    )


@dataclass
class SeasonalAnalysisPolicyView:
    """How screens and exports show a seasonal analysis policy."""

    code: str
    label: str
    ends_at: str
    name: str
    locale: str
    status_label: str


def to_seasonal_analysis_policy_view(item: SeasonalAnalysisPolicy) -> SeasonalAnalysisPolicyView:
    return SeasonalAnalysisPolicyView(
        code=item.code,
        label=item.label,
        ends_at=str(item.ends_at),
        name=item.name,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_analysis_policy_views(items: list[SeasonalAnalysisPolicy]) -> list[SeasonalAnalysisPolicyView]:
    views: list[SeasonalAnalysisPolicyView] = []
    for item in items:
        views.append(to_seasonal_analysis_policy_view(item))
    return views


def sum_seasonal_analysis_policy_view(view: SeasonalAnalysisPolicyView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


def seasonal_analysis_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_seasonal_analysis_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-analysis-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_analysis_policy_code(code: str) -> str:
    """Puts a seasonal analysis policy code in its canonical SAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAP-"):
        return clean
    return f"SAP-{clean.replace(' ', '-')}"


def merge_seasonal_analysis_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
