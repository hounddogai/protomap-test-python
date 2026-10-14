"""Weighted purpose digests: the record, its policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class WeightedPurposeDigestStatus(StrEnum):
    """Where a weighted purpose digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedPurposeDigest:
    """The record of a weighted purpose digest and its current status."""

    code: str
    title: str
    grace_days: int
    currency: str
    feature_name: str
    reviewer: str
    phone: str
    status: WeightedPurposeDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPurposeDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedPurposeDigestStatus) -> bool:
        match self.status:
            case WeightedPurposeDigestStatus.CREATED:
                return next_ == WeightedPurposeDigestStatus.PUBLISHED or next_ == WeightedPurposeDigestStatus.RETIRED
            case WeightedPurposeDigestStatus.VALIDATED:
                match next_:
                    case WeightedPurposeDigestStatus.PUBLISHED | WeightedPurposeDigestStatus.RETIRED:
                        return True
                return False
            case WeightedPurposeDigestStatus.PUBLISHED:
                return next_ == WeightedPurposeDigestStatus.RETIRED
        return False

    def move_to(self, next_: WeightedPurposeDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted purpose digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted purpose digest'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> WeightedPurposeDigest:
        return WeightedPurposeDigest(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            currency=self.currency,
            feature_name=self.feature_name,
            reviewer=self.reviewer,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_purpose_digest(code: str, title: str) -> WeightedPurposeDigest:
    """Starts a weighted purpose digest in status created."""
    return WeightedPurposeDigest(
        code=code,
        title=title,
        grace_days=0,
        currency="",
        feature_name="",
        reviewer="",
        phone="",
        status=WeightedPurposeDigestStatus.CREATED,
    )


def weighted_purpose_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37258.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37258.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_purpose_digest(score: float) -> str:
    """Names the band a weighted purpose digest score falls in."""
    if score < 61.1:
        return "minimal"
    if score < 66.5:
        return "ok"
    return "high"


def weighted_purpose_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
