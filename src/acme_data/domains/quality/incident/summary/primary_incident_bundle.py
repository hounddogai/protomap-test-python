"""Primary incident bundles: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryIncidentBundleStatus(StrEnum):
    """Where a primary incident bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryIncidentBundle:
    """One primary incident bundle, with what the planners need to act on it."""

    code: str
    label: str
    threshold: float
    grace_days: int
    limit: int
    drift: float
    version: int
    ends_at: int
    status: PrimaryIncidentBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIncidentBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIncidentBundleStatus) -> bool:
        match self.status:
            case PrimaryIncidentBundleStatus.OPEN:
                match next_:
                    case PrimaryIncidentBundleStatus.REOPENED:
                        return True
                return False
            case PrimaryIncidentBundleStatus.IN_REVIEW:
                return next_ == PrimaryIncidentBundleStatus.REOPENED
            case PrimaryIncidentBundleStatus.RESOLVED:
                match next_:
                    case PrimaryIncidentBundleStatus.REOPENED | PrimaryIncidentBundleStatus.ARCHIVED:
                        return True
                return False
            case PrimaryIncidentBundleStatus.REOPENED:
                match next_:
                    case PrimaryIncidentBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryIncidentBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary incident bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.grace_days) + float(self.limit), 2)

    def copy(self) -> PrimaryIncidentBundle:
        return PrimaryIncidentBundle(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            grace_days=self.grace_days,
            limit=self.limit,
            drift=self.drift,
            version=self.version,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_incident_bundle(code: str, label: str) -> PrimaryIncidentBundle:
    """Starts a primary incident bundle in status open."""
    return PrimaryIncidentBundle(
        code=code,
        label=label,
        threshold=0.0,
        grace_days=0,
        limit=0,
        drift=0.0,
        version=0,
        ends_at=0,
        status=PrimaryIncidentBundleStatus.OPEN,
    )


class PrimaryIncidentBundleRule(Protocol):
    """A rule a primary incident bundle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIncidentBundle) -> list[str]: ...


@dataclass
class PrimaryIncidentBundleCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryIncidentBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryIncidentBundleCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryIncidentBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIncidentBundleLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryIncidentBundle) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryIncidentBundleLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryIncidentBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIncidentBundleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryIncidentBundle) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryIncidentBundleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryIncidentBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class PrimaryIncidentBundleValidator:
    """Runs every rule of a primary incident bundle."""

    rules: list[PrimaryIncidentBundleRule]

    def validate(self, item: PrimaryIncidentBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryIncidentBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIncidentBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_incident_bundle_validator() -> PrimaryIncidentBundleValidator:
    return PrimaryIncidentBundleValidator(
        rules=[PrimaryIncidentBundleCodePrefixRule(prefix="ACM"), PrimaryIncidentBundleCodeLengthRule(max_length=86400), PrimaryIncidentBundleLimitRangeRule(min=32, max=120), PrimaryIncidentBundleLabelLengthRule(max_length=80), PrimaryIncidentBundleThresholdRangeRule(min=3.9, max=3727.0), PrimaryIncidentBundleAllowedLabelRule(allowed=[])],
    )


@dataclass
class PrimaryIncidentBundleView:
    """How screens and exports show a primary incident bundle."""

    code_text: str
    label_text: str
    threshold: str
    grace_days: str
    limit: str
    drift_text: str
    version_text: str
    ends_at: str
    status_label: str


def to_primary_incident_bundle_view(item: PrimaryIncidentBundle) -> PrimaryIncidentBundleView:
    return PrimaryIncidentBundleView(
        code_text=item.code,
        label_text=item.label,
        threshold=format(item.threshold, ".2f"),
        grace_days=str(item.grace_days),
        limit=str(item.limit),
        drift_text=format(item.drift, ".2f"),
        version_text=str(item.version),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_incident_bundle_views(items: list[PrimaryIncidentBundle]) -> list[PrimaryIncidentBundleView]:
    views: list[PrimaryIncidentBundleView] = []
    for item in items:
        views.append(to_primary_incident_bundle_view(item))
    return views


def sum_primary_incident_bundle_view(view: PrimaryIncidentBundleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_grace_days = int(view.grace_days)
    parsed_limit = int(view.limit)
    return parsed_threshold + float(parsed_grace_days) + float(parsed_limit)


def probe_primary_incident_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-incident-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_incident_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
