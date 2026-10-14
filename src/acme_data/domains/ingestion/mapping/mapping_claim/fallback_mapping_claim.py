"""Fallback mapping claims: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackMappingClaimStatus(StrEnum):
    """Where a fallback mapping claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackMappingClaim:
    """The record of a fallback mapping claim and its current status."""

    code: str
    name: str
    archived: bool
    threshold: float
    label: str
    accuracy: float
    freshness_hours: int
    status: FallbackMappingClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMappingClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackMappingClaimStatus) -> bool:
        match self.status:
            case FallbackMappingClaimStatus.DRAFT:
                match next_:
                    case FallbackMappingClaimStatus.SUSPENDED | FallbackMappingClaimStatus.CLOSED:
                        return True
                return False
            case FallbackMappingClaimStatus.PENDING:
                return next_ == FallbackMappingClaimStatus.ACTIVE
            case FallbackMappingClaimStatus.ACTIVE:
                match next_:
                    case FallbackMappingClaimStatus.SUSPENDED | FallbackMappingClaimStatus.CLOSED:
                        return True
                return False
            case FallbackMappingClaimStatus.SUSPENDED:
                match next_:
                    case FallbackMappingClaimStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMappingClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback mapping claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(self.threshold + self.accuracy, 2)

    def copy(self) -> FallbackMappingClaim:
        return FallbackMappingClaim(
            code=self.code,
            name=self.name,
            archived=self.archived,
            threshold=self.threshold,
            label=self.label,
            accuracy=self.accuracy,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_mapping_claim(code: str, name: str) -> FallbackMappingClaim:
    """Starts a fallback mapping claim in status draft."""
    return FallbackMappingClaim(
        code=code,
        name=name,
        archived=False,
        threshold=0.0,
        label="",
        accuracy=0.0,
        freshness_hours=0,
        status=FallbackMappingClaimStatus.DRAFT,
    )


class FallbackMappingClaimRule(Protocol):
    """A rule a fallback mapping claim must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMappingClaim) -> list[str]: ...


@dataclass
class FallbackMappingClaimCodePrefixRule:
    prefix: str

    def check(self, item: FallbackMappingClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackMappingClaimCodeLengthRule:
    max_length: int

    def check(self, item: FallbackMappingClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMappingClaimLabelLengthRule:
    max_length: int

    def check(self, item: FallbackMappingClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMappingClaimAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FallbackMappingClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class FallbackMappingClaimValidator:
    """Runs every rule of a fallback mapping claim."""

    rules: list[FallbackMappingClaimRule]

    def validate(self, item: FallbackMappingClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackMappingClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMappingClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_mapping_claim_validator() -> FallbackMappingClaimValidator:
    return FallbackMappingClaimValidator(
        rules=[FallbackMappingClaimCodePrefixRule(prefix="Q"), FallbackMappingClaimCodeLengthRule(max_length=80), FallbackMappingClaimLabelLengthRule(max_length=32), FallbackMappingClaimAllowedLabelRule(allowed=["weighted", "scheduled", "lenient"])],
    )


@dataclass
class FallbackMappingClaimView:
    """How screens and exports show a fallback mapping claim."""

    code: str
    name: str
    archived: str
    threshold: str
    label: str
    accuracy: str
    freshness_hours: str
    status_label: str


def to_fallback_mapping_claim_view(item: FallbackMappingClaim) -> FallbackMappingClaimView:
    return FallbackMappingClaimView(
        code=item.code,
        name=item.name,
        archived=f"{item.archived}",
        threshold=format(item.threshold, ".2f"),
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_mapping_claim_views(items: list[FallbackMappingClaim]) -> list[FallbackMappingClaimView]:
    views: list[FallbackMappingClaimView] = []
    for item in items:
        views.append(to_fallback_mapping_claim_view(item))
    return views


def sum_fallback_mapping_claim_view(view: FallbackMappingClaimView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_accuracy = float(view.accuracy)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_threshold + parsed_accuracy + float(parsed_freshness_hours)


def merge_fallback_mapping_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_mapping_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
