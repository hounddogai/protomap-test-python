"""Legacy topic proposals: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LegacyTopicProposalStatus(StrEnum):
    """Where a legacy topic proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyTopicProposal:
    """The record of a legacy topic proposal and its current status."""

    code: str
    label: str
    reviewer: str
    checksum: str
    amount: float
    attributes: dict[str, str]
    starts_at: int
    currency: str
    grace_days: int
    drift: float
    updated_at: int
    status: LegacyTopicProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTopicProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyTopicProposalStatus) -> bool:
        match self.status:
            case LegacyTopicProposalStatus.OPEN:
                return next_ == LegacyTopicProposalStatus.IN_REVIEW or next_ == LegacyTopicProposalStatus.ARCHIVED
            case LegacyTopicProposalStatus.IN_REVIEW:
                return next_ == LegacyTopicProposalStatus.RESOLVED or next_ == LegacyTopicProposalStatus.REOPENED
            case LegacyTopicProposalStatus.RESOLVED:
                return next_ == LegacyTopicProposalStatus.ARCHIVED
            case LegacyTopicProposalStatus.REOPENED:
                match next_:
                    case LegacyTopicProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTopicProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy topic proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.amount - float(self.starts_at), 2)

    def copy(self) -> LegacyTopicProposal:
        return LegacyTopicProposal(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            checksum=self.checksum,
            amount=self.amount,
            attributes=self.attributes,
            starts_at=self.starts_at,
            currency=self.currency,
            grace_days=self.grace_days,
            drift=self.drift,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_topic_proposal(code: str, label: str) -> LegacyTopicProposal:
    """Starts a legacy topic proposal in status open."""
    return LegacyTopicProposal(
        code=code,
        label=label,
        reviewer="",
        checksum="",
        amount=0.0,
        attributes={},
        starts_at=0,
        currency="",
        grace_days=0,
        drift=0.0,
        updated_at=0,
        status=LegacyTopicProposalStatus.OPEN,
    )


class LegacyTopicProposalRule(Protocol):
    """A rule a legacy topic proposal must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTopicProposal) -> list[str]: ...


@dataclass
class LegacyTopicProposalChecksumLengthRule:
    max_length: int

    def check(self, item: LegacyTopicProposal) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTopicProposalAmountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTopicProposal) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class LegacyTopicProposalCodePrefixRule:
    prefix: str

    def check(self, item: LegacyTopicProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyTopicProposalDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTopicProposal) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTopicProposalValidator:
    """Runs every rule of a legacy topic proposal."""

    rules: list[LegacyTopicProposalRule]

    def validate(self, item: LegacyTopicProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTopicProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTopicProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_topic_proposal_validator() -> LegacyTopicProposalValidator:
    return LegacyTopicProposalValidator(
        rules=[LegacyTopicProposalChecksumLengthRule(max_length=32), LegacyTopicProposalAmountRangeRule(min=2.1, max=1841.1), LegacyTopicProposalCodePrefixRule(prefix="X"), LegacyTopicProposalDriftRangeRule(min=4.7, max=3696.0)],
    )


def legacy_topic_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def legacy_topic_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
