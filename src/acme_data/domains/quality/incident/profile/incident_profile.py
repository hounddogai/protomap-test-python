"""Incident profiles: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.manifests.primary_profile_manifest import (
    PrimaryProfileManifest,
    primary_profile_manifest_bucket,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class IncidentProfileStatus(StrEnum):
    """Where a incident profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IncidentProfile:
    """One incident profile, with what the planners need to act on it."""

    code: str
    label: str
    watermark: int
    priority: int
    discount: float
    sample_rate: float
    row_count: int
    reviewer: str
    status: IncidentProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IncidentProfileStatus) -> bool:
        match self.status:
            case IncidentProfileStatus.OPEN:
                return next_ == IncidentProfileStatus.RESOLVED or next_ == IncidentProfileStatus.REOPENED
            case IncidentProfileStatus.IN_REVIEW:
                match next_:
                    case IncidentProfileStatus.RESOLVED:
                        return True
                return False
            case IncidentProfileStatus.RESOLVED:
                match next_:
                    case IncidentProfileStatus.ARCHIVED:
                        return True
                return False
            case IncidentProfileStatus.REOPENED:
                return next_ == IncidentProfileStatus.ARCHIVED
        return False

    def move_to(self, next_: IncidentProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(float(self.watermark) - self.sample_rate, 2)

    def copy(self) -> IncidentProfile:
        return IncidentProfile(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            priority=self.priority,
            discount=self.discount,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_profile(code: str, label: str) -> IncidentProfile:
    """Starts a incident profile in status open."""
    return IncidentProfile(
        code=code,
        label=label,
        watermark=0,
        priority=0,
        discount=0.0,
        sample_rate=0.0,
        row_count=0,
        reviewer="",
        status=IncidentProfileStatus.OPEN,
    )


class IncidentProfileRule(Protocol):
    """A rule a incident profile must pass. Check returns its problems, or none."""

    def check(self, item: IncidentProfile) -> list[str]: ...


@dataclass
class IncidentProfileRequiredReviewerRule:
    message: str

    def check(self, item: IncidentProfile) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentProfileDiscountRangeRule:
    min: float
    max: float

    def check(self, item: IncidentProfile) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentProfileCodePrefixRule:
    prefix: str

    def check(self, item: IncidentProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentProfileValidator:
    """Runs every rule of a incident profile."""

    rules: list[IncidentProfileRule]

    def validate(self, item: IncidentProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_profile_validator() -> IncidentProfileValidator:
    return IncidentProfileValidator(
        rules=[IncidentProfileRequiredReviewerRule(message="incident profile needs an entry"), IncidentProfileDiscountRangeRule(min=7.7, max=502.4), IncidentProfileCodePrefixRule(prefix="OPS")],
    )


class IncidentProfileAdjuster(Protocol):
    """One step of the incident profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentProfile, value: float) -> float: ...


@dataclass
class RoundingIncidentProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelIncidentProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: IncidentProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IncidentProfileDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: IncidentProfile, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class PercentIncidentProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedIncidentProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentProfileEngine:
    """Runs the incident profile steps in order and keeps a trace of each."""

    steps: list[IncidentProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentProfile) -> float:
        current = item.projected_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_profile_engine(flags: Registry) -> IncidentProfileEngine:
    return IncidentProfileEngine(
        steps=[RoundingIncidentProfileAdjuster(step=0.05), LabelIncidentProfileAdjuster(factors={"west": 0.84, "north": 0.87, "retail": 0.97}), IncidentProfileDiscountOffsetAdjuster(weight=0.11), PercentIncidentProfileAdjuster(percent=14.1), FlaggedIncidentProfileAdjuster(flags=flags, flag="incident-profile-rolling", percent=1.5)],
        trace=[],
        floor=4.6,
        ceiling=46461.7,
    )


@dataclass
class IncidentProfileView:
    """How screens and exports show a incident profile."""

    code_text: str
    label: str
    watermark_text: str
    priority: str
    discount_text: str
    sample_rate_text: str
    row_count: str
    reviewer: str
    status_label: str


def to_incident_profile_view(item: IncidentProfile) -> IncidentProfileView:
    return IncidentProfileView(
        code_text=item.code,
        label=truncate(item.label, 64),
        watermark_text=str(item.watermark),
        priority=str(item.priority),
        discount_text=format(item.discount, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        row_count=str(item.row_count),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_incident_profile_views(items: list[IncidentProfile]) -> list[IncidentProfileView]:
    views: list[IncidentProfileView] = []
    for item in items:
        views.append(to_incident_profile_view(item))
    return views


def sum_incident_profile_view(view: IncidentProfileView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_priority = int(view.priority)
    parsed_discount = float(view.discount_text)
    return float(parsed_watermark) + float(parsed_priority) + parsed_discount


def incident_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_incident_profile(score: float) -> str:
    """Names the band a incident profile score falls in."""
    if score < 23.8:
        return "low"
    if score < 31.8:
        return "minimal"
    if score < 94.0:
        return "ok"
    if score < 95.7:
        return "medium"
    return "critical"


def incident_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5924.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5924.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_profile_manifests_for_profile(items: list[PrimaryProfileManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_incident_profiles_from_manifest(items: list[PrimaryProfileManifest]) -> list[IncidentProfile]:
    out: list[IncidentProfile] = []
    for item in items:
        derived = new_incident_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_incident_profile_extra(item: IncidentProfile) -> str:
    return primary_profile_manifest_bucket(item.projected_exposure())
