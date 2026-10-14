"""Lenient expectation claims: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class LenientExpectationClaimStatus(StrEnum):
    """Where a lenient expectation claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientExpectationClaim:
    """A lenient expectation claim. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    locale: str
    partition: str
    grace_days: int
    discount: float
    visible: bool
    active: bool
    attributes: dict[str, str]
    approved: bool
    status: LenientExpectationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationClaimStatus) -> bool:
        match self.status:
            case LenientExpectationClaimStatus.CREATED:
                match next_:
                    case LenientExpectationClaimStatus.PUBLISHED:
                        return True
                return False
            case LenientExpectationClaimStatus.VALIDATED:
                match next_:
                    case LenientExpectationClaimStatus.PUBLISHED | LenientExpectationClaimStatus.RETIRED:
                        return True
                return False
            case LenientExpectationClaimStatus.PUBLISHED:
                match next_:
                    case LenientExpectationClaimStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExpectationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.discount * float(self.grace_days), 2)

    def copy(self) -> LenientExpectationClaim:
        return LenientExpectationClaim(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            locale=self.locale,
            partition=self.partition,
            grace_days=self.grace_days,
            discount=self.discount,
            visible=self.visible,
            active=self.active,
            attributes=self.attributes,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_expectation_claim(code: str, name: str) -> LenientExpectationClaim:
    """Starts a lenient expectation claim in status created."""
    return LenientExpectationClaim(
        code=code,
        name=name,
        feature_name="",
        locale="",
        partition="",
        grace_days=0,
        discount=0.0,
        visible=False,
        active=False,
        attributes={},
        approved=False,
        status=LenientExpectationClaimStatus.CREATED,
    )


class LenientExpectationClaimRule(Protocol):
    """A rule a lenient expectation claim must pass. Check returns its problems, or none."""

    def check(self, item: LenientExpectationClaim) -> list[str]: ...


@dataclass
class LenientExpectationClaimRequiredLocaleRule:
    message: str

    def check(self, item: LenientExpectationClaim) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientExpectationClaimAllowedNameRule:
    allowed: list[str]

    def check(self, item: LenientExpectationClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class LenientExpectationClaimNameLengthRule:
    max_length: int

    def check(self, item: LenientExpectationClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExpectationClaimValidator:
    """Runs every rule of a lenient expectation claim."""

    rules: list[LenientExpectationClaimRule]

    def validate(self, item: LenientExpectationClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientExpectationClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExpectationClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_expectation_claim_validator() -> LenientExpectationClaimValidator:
    return LenientExpectationClaimValidator(
        rules=[LenientExpectationClaimRequiredLocaleRule(message="lenient expectation claim needs a value"), LenientExpectationClaimAllowedNameRule(allowed=["pending"]), LenientExpectationClaimNameLengthRule(max_length=1000)],
    )


def classify_lenient_expectation_claim(score: float) -> str:
    """Names the band a lenient expectation claim score falls in."""
    if score < 47.7:
        return "critical"
    if score < 54.2:
        return "watch"
    if score < 60.7:
        return "high"
    return "medium"


def lenient_expectation_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
