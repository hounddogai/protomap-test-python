"""Steward agreements: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.budget.global_tag_policy_budget import GlobalTagPolicyBudget
from acme_data.domains.catalogops.tag_policy.budget.tag_policy_review import normalize_tag_policy_review_code
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StewardAgreementStatus(StrEnum):
    """Where a steward agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StewardAgreement:
    """A steward agreement as the steward team keeps it."""

    code: str
    title: str
    score: float
    column: str
    channel: str
    row_count: int
    summary: str
    description: str
    window_days: int
    status: StewardAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StewardAgreementStatus) -> bool:
        match self.status:
            case StewardAgreementStatus.DRAFT:
                match next_:
                    case StewardAgreementStatus.PENDING | StewardAgreementStatus.ACTIVE:
                        return True
                return False
            case StewardAgreementStatus.PENDING:
                match next_:
                    case StewardAgreementStatus.ACTIVE | StewardAgreementStatus.CLOSED:
                        return True
                return False
            case StewardAgreementStatus.ACTIVE:
                return next_ == StewardAgreementStatus.SUSPENDED or next_ == StewardAgreementStatus.CLOSED
            case StewardAgreementStatus.SUSPENDED:
                return next_ == StewardAgreementStatus.CLOSED
        return False

    def move_to(self, next_: StewardAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.row_count) - float(self.window_days), 2)

    def copy(self) -> StewardAgreement:
        return StewardAgreement(
            code=self.code,
            title=self.title,
            score=self.score,
            column=self.column,
            channel=self.channel,
            row_count=self.row_count,
            summary=self.summary,
            description=self.description,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_steward_agreement(code: str, title: str) -> StewardAgreement:
    """Starts a steward agreement in status draft."""
    return StewardAgreement(
        code=code,
        title=title,
        score=0.0,
        column="",
        channel="",
        row_count=0,
        summary="",
        description="",
        window_days=0,
        status=StewardAgreementStatus.DRAFT,
    )


class StewardAgreementRule(Protocol):
    """A rule a steward agreement must pass. Check returns its problems, or none."""

    def check(self, item: StewardAgreement) -> list[str]: ...


@dataclass
class StewardAgreementRequiredColumnRule:
    message: str

    def check(self, item: StewardAgreement) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardAgreementColumnLengthRule:
    max_length: int

    def check(self, item: StewardAgreement) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardAgreementWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: StewardAgreement) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class StewardAgreementScoreRangeRule:
    min: float
    max: float

    def check(self, item: StewardAgreement) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardAgreementValidator:
    """Runs every rule of a steward agreement."""

    rules: list[StewardAgreementRule]

    def validate(self, item: StewardAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_agreement_validator() -> StewardAgreementValidator:
    return StewardAgreementValidator(
        rules=[StewardAgreementRequiredColumnRule(message="steward agreement needs a value"), StewardAgreementColumnLengthRule(max_length=1000), StewardAgreementWindowDaysRangeRule(min=16, max=16), StewardAgreementScoreRangeRule(min=9.1, max=1632.0)],
    )


def steward_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_steward_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_steward_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_tag_policy_budgets_for_agreement(items: list[GlobalTagPolicyBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_steward_agreements_from_budget(items: list[GlobalTagPolicyBudget]) -> list[StewardAgreement]:
    out: list[StewardAgreement] = []
    for item in items:
        derived = new_steward_agreement(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_steward_agreement(item: StewardAgreement) -> str:
    return normalize_tag_policy_review_code(item.code)
