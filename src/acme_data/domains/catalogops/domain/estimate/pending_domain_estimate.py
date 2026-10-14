"""Pending domain estimates: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PendingDomainEstimateStatus(StrEnum):
    """Where a pending domain estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingDomainEstimate:
    """A pending domain estimate. Its code is unique within a tenant."""

    code: str
    label: str
    reviewer: str
    ends_at: int
    active: bool
    bytes_scanned: int
    channel: str
    grace_days: int
    capacity: int
    drift: float
    status: PendingDomainEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDomainEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingDomainEstimateStatus) -> bool:
        match self.status:
            case PendingDomainEstimateStatus.DRAFT:
                match next_:
                    case PendingDomainEstimateStatus.PENDING | PendingDomainEstimateStatus.CLOSED:
                        return True
                return False
            case PendingDomainEstimateStatus.PENDING:
                match next_:
                    case PendingDomainEstimateStatus.SUSPENDED:
                        return True
                return False
            case PendingDomainEstimateStatus.ACTIVE:
                match next_:
                    case PendingDomainEstimateStatus.SUSPENDED:
                        return True
                return False
            case PendingDomainEstimateStatus.SUSPENDED:
                return next_ == PendingDomainEstimateStatus.CLOSED
        return False

    def move_to(self, next_: PendingDomainEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending domain estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(self.drift * float(self.bytes_scanned), 2)

    def copy(self) -> PendingDomainEstimate:
        return PendingDomainEstimate(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            active=self.active,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            grace_days=self.grace_days,
            capacity=self.capacity,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_domain_estimate(code: str, label: str) -> PendingDomainEstimate:
    """Starts a pending domain estimate in status draft."""
    return PendingDomainEstimate(
        code=code,
        label=label,
        reviewer="",
        ends_at=0,
        active=False,
        bytes_scanned=0,
        channel="",
        grace_days=0,
        capacity=0,
        drift=0.0,
        status=PendingDomainEstimateStatus.DRAFT,
    )


class PendingDomainEstimateRule(Protocol):
    """A rule a pending domain estimate must pass. Check returns its problems, or none."""

    def check(self, item: PendingDomainEstimate) -> list[str]: ...


@dataclass
class PendingDomainEstimateCodePrefixRule:
    prefix: str

    def check(self, item: PendingDomainEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingDomainEstimateReviewerLengthRule:
    max_length: int

    def check(self, item: PendingDomainEstimate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDomainEstimateAllowedChannelRule:
    allowed: list[str]

    def check(self, item: PendingDomainEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is above maximum"]
        return []


@dataclass
class PendingDomainEstimateGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingDomainEstimate) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PendingDomainEstimateValidator:
    """Runs every rule of a pending domain estimate."""

    rules: list[PendingDomainEstimateRule]

    def validate(self, item: PendingDomainEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDomainEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDomainEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_domain_estimate_validator() -> PendingDomainEstimateValidator:
    return PendingDomainEstimateValidator(
        rules=[PendingDomainEstimateCodePrefixRule(prefix="ACM"), PendingDomainEstimateReviewerLengthRule(max_length=32), PendingDomainEstimateAllowedChannelRule(allowed=["pending", "weighted"]), PendingDomainEstimateGraceDaysRangeRule(min=32, max=80)],
    )


@dataclass
class PendingDomainEstimateView:
    """How screens and exports show a pending domain estimate."""

    code: str
    label_text: str
    reviewer: str
    ends_at: str
    active: str
    bytes_scanned: str
    channel_text: str
    grace_days_text: str
    capacity: str
    drift: str
    status_label: str


def to_pending_domain_estimate_view(item: PendingDomainEstimate) -> PendingDomainEstimateView:
    return PendingDomainEstimateView(
        code=item.code,
        label_text=truncate(item.label, 120),
        reviewer=truncate(item.reviewer, 64),
        ends_at=str(item.ends_at),
        active=f"{item.active}",
        bytes_scanned=str(item.bytes_scanned),
        channel_text=item.channel,
        grace_days_text=str(item.grace_days),
        capacity=str(item.capacity),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_domain_estimate_views(items: list[PendingDomainEstimate]) -> list[PendingDomainEstimateView]:
    views: list[PendingDomainEstimateView] = []
    for item in items:
        views.append(to_pending_domain_estimate_view(item))
    return views


def sum_pending_domain_estimate_view(view: PendingDomainEstimateView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_ends_at) + float(parsed_bytes_scanned) + float(parsed_grace_days)


def pending_domain_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72115.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72115.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_pending_domain_estimate(score: float) -> str:
    """Names the band a pending domain estimate score falls in."""
    if score < 2.5:
        return "watch"
    if score < 58.4:
        return "ok"
    if score < 75.0:
        return "critical"
    if score < 88.0:
        return "minimal"
    return "medium"


def pending_domain_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
