"""Feature view overrides: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.score.feature_view_slot import FeatureViewSlot
from acme_data.domains.mlops.feature_view.score.legacy_feature_view_assignment import (
    legacy_feature_view_assignment_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class FeatureViewOverrideStatus(StrEnum):
    """Where a feature view override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewOverride:
    """The record of a feature view override and its current status."""

    code: str
    label: str
    capacity: int
    pinned: bool
    source: str
    status: FeatureViewOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewOverrideStatus) -> bool:
        match self.status:
            case FeatureViewOverrideStatus.REQUESTED:
                return next_ == FeatureViewOverrideStatus.EXPIRED
            case FeatureViewOverrideStatus.GRANTED:
                match next_:
                    case FeatureViewOverrideStatus.REVOKED:
                        return True
                return False
            case FeatureViewOverrideStatus.REVOKED:
                return next_ == FeatureViewOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: FeatureViewOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> FeatureViewOverride:
        return FeatureViewOverride(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            pinned=self.pinned,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_feature_view_override(code: str, label: str) -> FeatureViewOverride:
    """Starts a feature view override in status requested."""
    return FeatureViewOverride(
        code=code,
        label=label,
        capacity=0,
        pinned=False,
        source="",
        status=FeatureViewOverrideStatus.REQUESTED,
    )


class FeatureViewOverrideRule(Protocol):
    """A rule a feature view override must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewOverride) -> list[str]: ...


@dataclass
class FeatureViewOverrideLabelLengthRule:
    max_length: int

    def check(self, item: FeatureViewOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewOverrideAllowedSourceRule:
    allowed: list[str]

    def check(self, item: FeatureViewOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is inconsistent"]
        return []


@dataclass
class FeatureViewOverrideSourceLengthRule:
    max_length: int

    def check(self, item: FeatureViewOverride) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewOverrideCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewOverridePinnedGuardRule:
    limit: int

    def check(self, item: FeatureViewOverride) -> list[str]:
        if item.pinned and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class FeatureViewOverrideRequiredSourceRule:
    message: str

    def check(self, item: FeatureViewOverride) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewOverrideValidator:
    """Runs every rule of a feature view override."""

    rules: list[FeatureViewOverrideRule]

    def validate(self, item: FeatureViewOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_override_validator() -> FeatureViewOverrideValidator:
    return FeatureViewOverrideValidator(
        rules=[FeatureViewOverrideLabelLengthRule(max_length=3600), FeatureViewOverrideAllowedSourceRule(allowed=["capped"]), FeatureViewOverrideSourceLengthRule(max_length=86400), FeatureViewOverrideCodeLengthRule(max_length=32), FeatureViewOverridePinnedGuardRule(limit=64), FeatureViewOverrideRequiredSourceRule(message="feature view override needs this field")],
    )


@dataclass
class FeatureViewOverrideView:
    """How screens and exports show a feature view override."""

    code: str
    label: str
    capacity: str
    pinned: str
    source: str
    status_label: str


def to_feature_view_override_view(item: FeatureViewOverride) -> FeatureViewOverrideView:
    return FeatureViewOverrideView(
        code=truncate(item.code, 64),
        label=item.label,
        capacity=str(item.capacity),
        pinned=f"{item.pinned}",
        source=truncate(item.source, 64),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_override_views(items: list[FeatureViewOverride]) -> list[FeatureViewOverrideView]:
    views: list[FeatureViewOverrideView] = []
    for item in items:
        views.append(to_feature_view_override_view(item))
    return views


def sum_feature_view_override_view(view: FeatureViewOverrideView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


def merge_feature_view_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def feature_view_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def feature_view_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_feature_view_override(score: float) -> str:
    """Names the band a feature view override score falls in."""
    if score < 31.9:
        return "high"
    if score < 36.8:
        return "medium"
    if score < 64.0:
        return "critical"
    if score < 64.8:
        return "minimal"
    return "watch"


def summarize_feature_view_slots_for_override(items: list[FeatureViewSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_feature_view_overrides_from_slot(items: list[FeatureViewSlot]) -> list[FeatureViewOverride]:
    out: list[FeatureViewOverride] = []
    for item in items:
        derived = new_feature_view_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_feature_view_override(item: FeatureViewOverride) -> float:
    return legacy_feature_view_assignment_weight(9, True)
