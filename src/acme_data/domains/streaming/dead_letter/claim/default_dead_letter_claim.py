"""Default dead letter claims: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultDeadLetterClaimStatus(StrEnum):
    """Where a default dead letter claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultDeadLetterClaim:
    """The record of a default dead letter claim and its current status."""

    code: str
    name: str
    score: float
    minimum: float
    category: str
    revision: int
    version: int
    owner_team: str
    limit: int
    title: str
    owner_id: str
    status: DefaultDeadLetterClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeadLetterClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeadLetterClaimStatus) -> bool:
        match self.status:
            case DefaultDeadLetterClaimStatus.PLANNED:
                return next_ == DefaultDeadLetterClaimStatus.IN_PROGRESS or next_ == DefaultDeadLetterClaimStatus.CANCELLED
            case DefaultDeadLetterClaimStatus.SCHEDULED:
                return next_ == DefaultDeadLetterClaimStatus.COMPLETED or next_ == DefaultDeadLetterClaimStatus.CANCELLED
            case DefaultDeadLetterClaimStatus.IN_PROGRESS:
                match next_:
                    case DefaultDeadLetterClaimStatus.CANCELLED:
                        return True
                return False
            case DefaultDeadLetterClaimStatus.COMPLETED:
                return next_ == DefaultDeadLetterClaimStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultDeadLetterClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dead letter claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.score * float(self.limit), 2)

    def copy(self) -> DefaultDeadLetterClaim:
        return DefaultDeadLetterClaim(
            code=self.code,
            name=self.name,
            score=self.score,
            minimum=self.minimum,
            category=self.category,
            revision=self.revision,
            version=self.version,
            owner_team=self.owner_team,
            limit=self.limit,
            title=self.title,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_dead_letter_claim(code: str, name: str) -> DefaultDeadLetterClaim:
    """Starts a default dead letter claim in status planned."""
    return DefaultDeadLetterClaim(
        code=code,
        name=name,
        score=0.0,
        minimum=0.0,
        category="",
        revision=0,
        version=0,
        owner_team="",
        limit=0,
        title="",
        owner_id="",
        status=DefaultDeadLetterClaimStatus.PLANNED,
    )


class DefaultDeadLetterClaimRule(Protocol):
    """A rule a default dead letter claim must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeadLetterClaim) -> list[str]: ...


@dataclass
class DefaultDeadLetterClaimOwnerTeamLengthRule:
    max_length: int

    def check(self, item: DefaultDeadLetterClaim) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeadLetterClaimRequiredCodeRule:
    message: str

    def check(self, item: DefaultDeadLetterClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeadLetterClaimNameLengthRule:
    max_length: int

    def check(self, item: DefaultDeadLetterClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeadLetterClaimValidator:
    """Runs every rule of a default dead letter claim."""

    rules: list[DefaultDeadLetterClaimRule]

    def validate(self, item: DefaultDeadLetterClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDeadLetterClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeadLetterClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dead_letter_claim_validator() -> DefaultDeadLetterClaimValidator:
    return DefaultDeadLetterClaimValidator(
        rules=[DefaultDeadLetterClaimOwnerTeamLengthRule(max_length=86400), DefaultDeadLetterClaimRequiredCodeRule(message="default dead letter claim needs this field"), DefaultDeadLetterClaimNameLengthRule(max_length=1000)],
    )


def default_dead_letter_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_dead_letter_claim(score: float) -> str:
    """Names the band a default dead letter claim score falls in."""
    if score < 28.8:
        return "ok"
    if score < 91.9:
        return "high"
    if score < 95.5:
        return "minimal"
    return "medium"


def merge_default_dead_letter_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_dead_letter_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-dead-letter-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
