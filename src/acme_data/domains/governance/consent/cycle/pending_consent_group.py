"""Pending consent groups: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingConsentGroupStatus(StrEnum):
    """Where a pending consent group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingConsentGroup:
    """A pending consent group as the consent team keeps it."""

    code: str
    title: str
    maximum: float
    grace_days: int
    channel: str
    label: str
    accuracy: float
    weight: float
    ceiling: float
    column: str
    budget: float
    status: PendingConsentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsentGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingConsentGroupStatus) -> bool:
        match self.status:
            case PendingConsentGroupStatus.REQUESTED:
                match next_:
                    case PendingConsentGroupStatus.REVOKED | PendingConsentGroupStatus.EXPIRED:
                        return True
                return False
            case PendingConsentGroupStatus.GRANTED:
                return next_ == PendingConsentGroupStatus.EXPIRED
            case PendingConsentGroupStatus.REVOKED:
                return next_ == PendingConsentGroupStatus.EXPIRED
        return False

    def move_to(self, next_: PendingConsentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consent group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending consent group'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.accuracy * self.maximum, 2)

    def copy(self) -> PendingConsentGroup:
        return PendingConsentGroup(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            grace_days=self.grace_days,
            channel=self.channel,
            label=self.label,
            accuracy=self.accuracy,
            weight=self.weight,
            ceiling=self.ceiling,
            column=self.column,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_consent_group(code: str, title: str) -> PendingConsentGroup:
    """Starts a pending consent group in status requested."""
    return PendingConsentGroup(
        code=code,
        title=title,
        maximum=0.0,
        grace_days=0,
        channel="",
        label="",
        accuracy=0.0,
        weight=0.0,
        ceiling=0.0,
        column="",
        budget=0.0,
        status=PendingConsentGroupStatus.REQUESTED,
    )


class PendingConsentGroupRule(Protocol):
    """A rule a pending consent group must pass. Check returns its problems, or none."""

    def check(self, item: PendingConsentGroup) -> list[str]: ...


@dataclass
class PendingConsentGroupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PendingConsentGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class PendingConsentGroupLabelLengthRule:
    max_length: int

    def check(self, item: PendingConsentGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConsentGroupAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingConsentGroup) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingConsentGroupRequiredTitleRule:
    message: str

    def check(self, item: PendingConsentGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentGroupValidator:
    """Runs every rule of a pending consent group."""

    rules: list[PendingConsentGroupRule]

    def validate(self, item: PendingConsentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingConsentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConsentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_consent_group_validator() -> PendingConsentGroupValidator:
    return PendingConsentGroupValidator(
        rules=[PendingConsentGroupAllowedLabelRule(allowed=["strict"]), PendingConsentGroupLabelLengthRule(max_length=64), PendingConsentGroupAccuracyRangeRule(min=4.0, max=4944.8), PendingConsentGroupRequiredTitleRule(message="pending consent group needs a value")],
    )


@dataclass
class PendingConsentGroupView:
    """How screens and exports show a pending consent group."""

    code: str
    title: str
    maximum: str
    grace_days_text: str
    channel_text: str
    label: str
    accuracy: str
    weight: str
    ceiling_text: str
    column: str
    budget: str
    status_label: str


def to_pending_consent_group_view(item: PendingConsentGroup) -> PendingConsentGroupView:
    return PendingConsentGroupView(
        code=item.code,
        title=truncate(item.title, 120),
        maximum=format(item.maximum, ".2f"),
        grace_days_text=str(item.grace_days),
        channel_text=truncate(item.channel, 120),
        label=truncate(item.label, 40),
        accuracy=format(item.accuracy, ".2f"),
        weight=format(item.weight, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        column=item.column,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_consent_group_views(items: list[PendingConsentGroup]) -> list[PendingConsentGroupView]:
    views: list[PendingConsentGroupView] = []
    for item in items:
        views.append(to_pending_consent_group_view(item))
    return views


def sum_pending_consent_group_view(view: PendingConsentGroupView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_grace_days = int(view.grace_days_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_maximum + float(parsed_grace_days) + parsed_accuracy


def probe_pending_consent_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-consent-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_consent_group(score: float) -> str:
    """Names the band a pending consent group score falls in."""
    if score < 22.7:
        return "ok"
    if score < 23.8:
        return "high"
    if score < 56.4:
        return "elevated"
    if score < 95.9:
        return "medium"
    return "low"
