"""Weighted rule set bundles: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.segment.profile_group import ProfileGroup
from acme_data.domains.quality.profile.segment.weighted_profile_record import classify_weighted_profile_record
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class WeightedRuleSetBundleStatus(StrEnum):
    """Where a weighted rule set bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedRuleSetBundle:
    """One weighted rule set bundle, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    capacity: int
    updated_at: int
    pinned: bool
    minimum: float
    priority: int
    status: WeightedRuleSetBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRuleSetBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedRuleSetBundleStatus) -> bool:
        match self.status:
            case WeightedRuleSetBundleStatus.REQUESTED:
                match next_:
                    case WeightedRuleSetBundleStatus.EXPIRED:
                        return True
                return False
            case WeightedRuleSetBundleStatus.GRANTED:
                return next_ == WeightedRuleSetBundleStatus.REVOKED or next_ == WeightedRuleSetBundleStatus.EXPIRED
            case WeightedRuleSetBundleStatus.REVOKED:
                match next_:
                    case WeightedRuleSetBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedRuleSetBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted rule set bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(float(self.updated_at) - self.minimum, 2)

    def copy(self) -> WeightedRuleSetBundle:
        return WeightedRuleSetBundle(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            capacity=self.capacity,
            updated_at=self.updated_at,
            pinned=self.pinned,
            minimum=self.minimum,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_rule_set_bundle(code: str, label: str) -> WeightedRuleSetBundle:
    """Starts a weighted rule set bundle in status requested."""
    return WeightedRuleSetBundle(
        code=code,
        label=label,
        maximum=0.0,
        capacity=0,
        updated_at=0,
        pinned=False,
        minimum=0.0,
        priority=0,
        status=WeightedRuleSetBundleStatus.REQUESTED,
    )


class WeightedRuleSetBundleRule(Protocol):
    """A rule a weighted rule set bundle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRuleSetBundle) -> list[str]: ...


@dataclass
class WeightedRuleSetBundleLabelLengthRule:
    max_length: int

    def check(self, item: WeightedRuleSetBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRuleSetBundleRequiredLabelRule:
    message: str

    def check(self, item: WeightedRuleSetBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRuleSetBundleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedRuleSetBundle) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class WeightedRuleSetBundleCodeLengthRule:
    max_length: int

    def check(self, item: WeightedRuleSetBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRuleSetBundleCodePrefixRule:
    prefix: str

    def check(self, item: WeightedRuleSetBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedRuleSetBundleValidator:
    """Runs every rule of a weighted rule set bundle."""

    rules: list[WeightedRuleSetBundleRule]

    def validate(self, item: WeightedRuleSetBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedRuleSetBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRuleSetBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_rule_set_bundle_validator() -> WeightedRuleSetBundleValidator:
    return WeightedRuleSetBundleValidator(
        rules=[WeightedRuleSetBundleLabelLengthRule(max_length=80), WeightedRuleSetBundleRequiredLabelRule(message="weighted rule set bundle needs a value"), WeightedRuleSetBundleCapacityRangeRule(min=16, max=32), WeightedRuleSetBundleCodeLengthRule(max_length=3600), WeightedRuleSetBundleCodePrefixRule(prefix="REF")],
    )


def classify_weighted_rule_set_bundle(score: float) -> str:
    """Names the band a weighted rule set bundle score falls in."""
    if score < 36.4:
        return "medium"
    if score < 49.6:
        return "critical"
    return "low"


def merge_weighted_rule_set_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_profile_groups_for_bundle(items: list[ProfileGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_weighted_rule_set_bundles_from_group(items: list[ProfileGroup]) -> list[WeightedRuleSetBundle]:
    out: list[WeightedRuleSetBundle] = []
    for item in items:
        derived = new_weighted_rule_set_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_weighted_rule_set_bundle(item: WeightedRuleSetBundle) -> str:
    return classify_weighted_profile_record(item.net_load())
