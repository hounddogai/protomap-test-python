"""Weighted throttle quotas: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedThrottleQuotaStatus(StrEnum):
    """Where a weighted throttle quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedThrottleQuota:
    """A weighted throttle quota. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    tags: list[str]
    expires_at: int
    title: str
    status: WeightedThrottleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedThrottleQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedThrottleQuotaStatus) -> bool:
        match self.status:
            case WeightedThrottleQuotaStatus.PLANNED:
                return next_ == WeightedThrottleQuotaStatus.IN_PROGRESS or next_ == WeightedThrottleQuotaStatus.COMPLETED
            case WeightedThrottleQuotaStatus.SCHEDULED:
                match next_:
                    case WeightedThrottleQuotaStatus.COMPLETED | WeightedThrottleQuotaStatus.CANCELLED:
                        return True
                return False
            case WeightedThrottleQuotaStatus.IN_PROGRESS:
                return next_ == WeightedThrottleQuotaStatus.CANCELLED
            case WeightedThrottleQuotaStatus.COMPLETED:
                return next_ == WeightedThrottleQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedThrottleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted throttle quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted throttle quota'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> WeightedThrottleQuota:
        return WeightedThrottleQuota(
            code=self.code,
            label=self.label,
            visible=self.visible,
            tags=self.tags,
            expires_at=self.expires_at,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_throttle_quota(code: str, label: str) -> WeightedThrottleQuota:
    """Starts a weighted throttle quota in status planned."""
    return WeightedThrottleQuota(
        code=code,
        label=label,
        visible=False,
        tags=[],
        expires_at=0,
        title="",
        status=WeightedThrottleQuotaStatus.PLANNED,
    )


class WeightedThrottleQuotaRule(Protocol):
    """A rule a weighted throttle quota must pass. Check returns its problems, or none."""

    def check(self, item: WeightedThrottleQuota) -> list[str]: ...


@dataclass
class WeightedThrottleQuotaLabelLengthRule:
    max_length: int

    def check(self, item: WeightedThrottleQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedThrottleQuotaRequiredLabelRule:
    message: str

    def check(self, item: WeightedThrottleQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedThrottleQuotaRequiredTitleRule:
    message: str

    def check(self, item: WeightedThrottleQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedThrottleQuotaTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: WeightedThrottleQuota) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class WeightedThrottleQuotaValidator:
    """Runs every rule of a weighted throttle quota."""

    rules: list[WeightedThrottleQuotaRule]

    def validate(self, item: WeightedThrottleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedThrottleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedThrottleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_throttle_quota_validator() -> WeightedThrottleQuotaValidator:
    return WeightedThrottleQuotaValidator(
        rules=[WeightedThrottleQuotaLabelLengthRule(max_length=80), WeightedThrottleQuotaRequiredLabelRule(message="weighted throttle quota needs this field"), WeightedThrottleQuotaRequiredTitleRule(message="weighted throttle quota needs a value"), WeightedThrottleQuotaTagsLimitRule(max_count=255, banned=["scheduled"])],
    )


def classify_weighted_throttle_quota(score: float) -> str:
    """Names the band a weighted throttle quota score falls in."""
    if score < 2.5:
        return "critical"
    if score < 22.2:
        return "ok"
    if score < 30.7:
        return "elevated"
    if score < 43.2:
        return "minimal"
    return "medium"


def weighted_throttle_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98567.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98567.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_throttle_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-throttle-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
