"""Tag policy claims: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.snapshot.fallback_certification_manifest import (
    fallback_certification_manifest_bucket,
)
from acme_data.domains.catalogops.certification.snapshot.scheduled_certification_metric import (
    ScheduledCertificationMetric,
)
from acme_data.domains.catalogops.classification.classification_baseline.default_classification_review import (
    DefaultClassificationReview,
    default_classification_review_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyClaimStatus(StrEnum):
    """Where a tag policy claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TagPolicyClaim:
    """A tag policy claim as the tag policy team keeps it."""

    code: str
    title: str
    expires_at: int
    drift: float
    duration_minutes: int
    priority: int
    row_count: int
    model_id: str
    status: TagPolicyClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyClaimStatus) -> bool:
        match self.status:
            case TagPolicyClaimStatus.OPEN:
                match next_:
                    case TagPolicyClaimStatus.IN_REVIEW | TagPolicyClaimStatus.RESOLVED:
                        return True
                return False
            case TagPolicyClaimStatus.IN_REVIEW:
                return next_ == TagPolicyClaimStatus.ARCHIVED
            case TagPolicyClaimStatus.RESOLVED:
                return next_ == TagPolicyClaimStatus.REOPENED or next_ == TagPolicyClaimStatus.ARCHIVED
            case TagPolicyClaimStatus.REOPENED:
                return next_ == TagPolicyClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: TagPolicyClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'tag policy claim'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.drift * float(self.duration_minutes), 2)

    def copy(self) -> TagPolicyClaim:
        return TagPolicyClaim(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            drift=self.drift,
            duration_minutes=self.duration_minutes,
            priority=self.priority,
            row_count=self.row_count,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_claim(code: str, title: str) -> TagPolicyClaim:
    """Starts a tag policy claim in status open."""
    return TagPolicyClaim(
        code=code,
        title=title,
        expires_at=0,
        drift=0.0,
        duration_minutes=0,
        priority=0,
        row_count=0,
        model_id="",
        status=TagPolicyClaimStatus.OPEN,
    )


class TagPolicyClaimRule(Protocol):
    """A rule a tag policy claim must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyClaim) -> list[str]: ...


@dataclass
class TagPolicyClaimDriftRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyClaim) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyClaimPriorityRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyClaim) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyClaimDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyClaim) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyClaimCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyClaimValidator:
    """Runs every rule of a tag policy claim."""

    rules: list[TagPolicyClaimRule]

    def validate(self, item: TagPolicyClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_claim_validator() -> TagPolicyClaimValidator:
    return TagPolicyClaimValidator(
        rules=[TagPolicyClaimDriftRangeRule(min=9.3, max=996.1), TagPolicyClaimPriorityRangeRule(min=16, max=32), TagPolicyClaimDurationMinutesRangeRule(min=64, max=1000), TagPolicyClaimCodeLengthRule(max_length=32)],
    )


@dataclass
class TagPolicyClaimView:
    """How screens and exports show a tag policy claim."""

    code: str
    title: str
    expires_at: str
    drift: str
    duration_minutes: str
    priority: str
    row_count: str
    model_id: str
    status_label: str


def to_tag_policy_claim_view(item: TagPolicyClaim) -> TagPolicyClaimView:
    return TagPolicyClaimView(
        code=truncate(item.code, 64),
        title=item.title,
        expires_at=str(item.expires_at),
        drift=format(item.drift, ".2f"),
        duration_minutes=str(item.duration_minutes),
        priority=str(item.priority),
        row_count=str(item.row_count),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_claim_views(items: list[TagPolicyClaim]) -> list[TagPolicyClaimView]:
    views: list[TagPolicyClaimView] = []
    for item in items:
        views.append(to_tag_policy_claim_view(item))
    return views


def sum_tag_policy_claim_view(view: TagPolicyClaimView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_drift = float(view.drift)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_expires_at) + parsed_drift + float(parsed_duration_minutes)


@dataclass
class TagPolicyClaimReport:
    """Totals of tag policy claims by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_tag_policy_claim_report(title: str, items: list[TagPolicyClaim], clock: Clock) -> TagPolicyClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicyClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_tag_policy_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tag_policy_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tag_policy_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_classification_reviews_for_claim(
    items: list[DefaultClassificationReview],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_tag_policy_claims_from_review(items: list[DefaultClassificationReview]) -> list[TagPolicyClaim]:
    out: list[TagPolicyClaim] = []
    for item in items:
        derived = new_tag_policy_claim(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_tag_policy_claim(item: TagPolicyClaim) -> float:
    return default_classification_review_weight(1, True)


def summarize_scheduled_certification_metrics_for_claim(
    items: list[ScheduledCertificationMetric],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_tag_policy_claims_from_metric(items: list[ScheduledCertificationMetric]) -> list[TagPolicyClaim]:
    out: list[TagPolicyClaim] = []
    for item in items:
        derived = new_tag_policy_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_tag_policy_claim(item: TagPolicyClaim) -> str:
    return fallback_certification_manifest_bucket(item.adjusted_exposure())
