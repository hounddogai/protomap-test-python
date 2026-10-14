"""Primary incident estimates: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.preference.primary_profile_preference import (
    PrimaryProfilePreference,
    classify_primary_profile_preference,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class PrimaryIncidentEstimateStatus(StrEnum):
    """Where a primary incident estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryIncidentEstimate:
    """The record of a primary incident estimate and its current status."""

    code: str
    label: str
    dataset_id: str
    summary: str
    expires_at: int
    status: PrimaryIncidentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIncidentEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIncidentEstimateStatus) -> bool:
        match self.status:
            case PrimaryIncidentEstimateStatus.IDLE:
                match next_:
                    case PrimaryIncidentEstimateStatus.READY | PrimaryIncidentEstimateStatus.STOPPED:
                        return True
                return False
            case PrimaryIncidentEstimateStatus.WARMING:
                return next_ == PrimaryIncidentEstimateStatus.READY or next_ == PrimaryIncidentEstimateStatus.DRAINING
            case PrimaryIncidentEstimateStatus.READY:
                match next_:
                    case PrimaryIncidentEstimateStatus.DRAINING | PrimaryIncidentEstimateStatus.STOPPED:
                        return True
                return False
            case PrimaryIncidentEstimateStatus.DRAINING:
                return next_ == PrimaryIncidentEstimateStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryIncidentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary incident estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary incident estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> PrimaryIncidentEstimate:
        return PrimaryIncidentEstimate(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            summary=self.summary,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_incident_estimate(code: str, label: str) -> PrimaryIncidentEstimate:
    """Starts a primary incident estimate in status idle."""
    return PrimaryIncidentEstimate(
        code=code,
        label=label,
        dataset_id="",
        summary="",
        expires_at=0,
        status=PrimaryIncidentEstimateStatus.IDLE,
    )


class PrimaryIncidentEstimateRule(Protocol):
    """A rule a primary incident estimate must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIncidentEstimate) -> list[str]: ...


@dataclass
class PrimaryIncidentEstimateRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryIncidentEstimate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryIncidentEstimateLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryIncidentEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIncidentEstimateCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryIncidentEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIncidentEstimateExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryIncidentEstimate) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryIncidentEstimateValidator:
    """Runs every rule of a primary incident estimate."""

    rules: list[PrimaryIncidentEstimateRule]

    def validate(self, item: PrimaryIncidentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryIncidentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIncidentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_incident_estimate_validator() -> PrimaryIncidentEstimateValidator:
    return PrimaryIncidentEstimateValidator(
        rules=[PrimaryIncidentEstimateRequiredSummaryRule(message="primary incident estimate needs an entry"), PrimaryIncidentEstimateLabelLengthRule(max_length=86400), PrimaryIncidentEstimateCodeLengthRule(max_length=80), PrimaryIncidentEstimateExpiresAtRangeRule(min=80, max=3600)],
    )


def classify_primary_incident_estimate(score: float) -> str:
    """Names the band a primary incident estimate score falls in."""
    if score < 32.8:
        return "ok"
    if score < 38.6:
        return "low"
    return "watch"


def merge_primary_incident_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_incident_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def primary_incident_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40702.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40702.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_profile_preferences_for_estimate(items: list[PrimaryProfilePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_primary_incident_estimates_from_preference(
    items: list[PrimaryProfilePreference],
) -> list[PrimaryIncidentEstimate]:
    out: list[PrimaryIncidentEstimate] = []
    for item in items:
        derived = new_primary_incident_estimate(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_primary_incident_estimate(item: PrimaryIncidentEstimate) -> str:
    return classify_primary_profile_preference(item.measured_value())
