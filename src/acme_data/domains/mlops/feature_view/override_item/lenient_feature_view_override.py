"""Lenient feature view overrides: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.score.legacy_training_run_score import LegacyTrainingRunScore
from acme_data.domains.mlops.training_run.score.pending_training_run_slot import (
    normalize_pending_training_run_slot_code,
)
from acme_data.kit.text import normalize, truncate


class LenientFeatureViewOverrideStatus(StrEnum):
    """Where a lenient feature view override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientFeatureViewOverride:
    """A lenient feature view override. Its code is unique within a tenant."""

    code: str
    name: str
    timezone: str
    quantity: int
    phone: str
    channel: str
    duration_minutes: int
    owner_id: str
    description: str
    floor_value: float
    status: LenientFeatureViewOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientFeatureViewOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientFeatureViewOverrideStatus) -> bool:
        match self.status:
            case LenientFeatureViewOverrideStatus.PROPOSED:
                match next_:
                    case LenientFeatureViewOverrideStatus.APPROVED | LenientFeatureViewOverrideStatus.WITHDRAWN:
                        return True
                return False
            case LenientFeatureViewOverrideStatus.APPROVED:
                return next_ == LenientFeatureViewOverrideStatus.REJECTED
            case LenientFeatureViewOverrideStatus.REJECTED:
                return next_ == LenientFeatureViewOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientFeatureViewOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient feature view override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.quantity) - float(self.duration_minutes), 2)

    def copy(self) -> LenientFeatureViewOverride:
        return LenientFeatureViewOverride(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            quantity=self.quantity,
            phone=self.phone,
            channel=self.channel,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            description=self.description,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_feature_view_override(code: str, name: str) -> LenientFeatureViewOverride:
    """Starts a lenient feature view override in status proposed."""
    return LenientFeatureViewOverride(
        code=code,
        name=name,
        timezone="",
        quantity=0,
        phone="",
        channel="",
        duration_minutes=0,
        owner_id="",
        description="",
        floor_value=0.0,
        status=LenientFeatureViewOverrideStatus.PROPOSED,
    )


class LenientFeatureViewOverrideRule(Protocol):
    """A rule a lenient feature view override must pass. Check returns its problems, or none."""

    def check(self, item: LenientFeatureViewOverride) -> list[str]: ...


@dataclass
class LenientFeatureViewOverrideQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LenientFeatureViewOverride) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LenientFeatureViewOverrideDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientFeatureViewOverride) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class LenientFeatureViewOverrideCodePrefixRule:
    prefix: str

    def check(self, item: LenientFeatureViewOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientFeatureViewOverrideRequiredTimezoneRule:
    message: str

    def check(self, item: LenientFeatureViewOverride) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewOverrideFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LenientFeatureViewOverride) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class LenientFeatureViewOverrideCodeLengthRule:
    max_length: int

    def check(self, item: LenientFeatureViewOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientFeatureViewOverrideValidator:
    """Runs every rule of a lenient feature view override."""

    rules: list[LenientFeatureViewOverrideRule]

    def validate(self, item: LenientFeatureViewOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientFeatureViewOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientFeatureViewOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_feature_view_override_validator() -> LenientFeatureViewOverrideValidator:
    return LenientFeatureViewOverrideValidator(
        rules=[LenientFeatureViewOverrideQuantityRangeRule(min=32, max=255), LenientFeatureViewOverrideDurationMinutesRangeRule(min=1000, max=3600), LenientFeatureViewOverrideCodePrefixRule(prefix="REF"), LenientFeatureViewOverrideRequiredTimezoneRule(message="lenient feature view override needs an entry"), LenientFeatureViewOverrideFloorValueRangeRule(min=9.7, max=1156.6), LenientFeatureViewOverrideCodeLengthRule(max_length=1000)],
    )


@dataclass
class LenientFeatureViewOverrideView:
    """How screens and exports show a lenient feature view override."""

    code_text: str
    name: str
    timezone: str
    quantity: str
    phone_text: str
    channel: str
    duration_minutes: str
    owner_id: str
    description: str
    floor_value: str
    status_label: str


def to_lenient_feature_view_override_view(item: LenientFeatureViewOverride) -> LenientFeatureViewOverrideView:
    return LenientFeatureViewOverrideView(
        code_text=item.code,
        name=item.name,
        timezone=item.timezone,
        quantity=str(item.quantity),
        phone_text=truncate(item.phone, 64),
        channel=item.channel,
        duration_minutes=str(item.duration_minutes),
        owner_id=item.owner_id,
        description=item.description,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_feature_view_override_views(
    items: list[LenientFeatureViewOverride],
) -> list[LenientFeatureViewOverrideView]:
    views: list[LenientFeatureViewOverrideView] = []
    for item in items:
        views.append(to_lenient_feature_view_override_view(item))
    return views


def sum_lenient_feature_view_override_view(view: LenientFeatureViewOverrideView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_quantity) + float(parsed_duration_minutes) + parsed_floor_value


def classify_lenient_feature_view_override(score: float) -> str:
    """Names the band a lenient feature view override score falls in."""
    if score < 20.8:
        return "critical"
    if score < 54.7:
        return "minimal"
    return "high"


def lenient_feature_view_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92203.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92203.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_training_run_scores_for_override(items: list[LegacyTrainingRunScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_lenient_feature_view_overrides_from_score(
    items: list[LegacyTrainingRunScore],
) -> list[LenientFeatureViewOverride]:
    out: list[LenientFeatureViewOverride] = []
    for item in items:
        derived = new_lenient_feature_view_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_lenient_feature_view_override(item: LenientFeatureViewOverride) -> str:
    return normalize_pending_training_run_slot_code(item.code)
