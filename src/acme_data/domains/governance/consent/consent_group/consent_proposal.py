"""Consent proposals: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ConsentProposalStatus(StrEnum):
    """Where a consent proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsentProposal:
    """A consent proposal. Its code is unique within a tenant."""

    code: str
    label: str
    maximum: float
    phone: str
    category: str
    status: ConsentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsentProposalStatus) -> bool:
        match self.status:
            case ConsentProposalStatus.OPEN:
                match next_:
                    case ConsentProposalStatus.RESOLVED | ConsentProposalStatus.REOPENED:
                        return True
                return False
            case ConsentProposalStatus.IN_REVIEW:
                return next_ == ConsentProposalStatus.REOPENED or next_ == ConsentProposalStatus.ARCHIVED
            case ConsentProposalStatus.RESOLVED:
                match next_:
                    case ConsentProposalStatus.REOPENED | ConsentProposalStatus.ARCHIVED:
                        return True
                return False
            case ConsentProposalStatus.REOPENED:
                return next_ == ConsentProposalStatus.ARCHIVED
        return False

    def move_to(self, next_: ConsentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consent proposal'} {self.code}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> ConsentProposal:
        return ConsentProposal(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            phone=self.phone,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consent_proposal(code: str, label: str) -> ConsentProposal:
    """Starts a consent proposal in status open."""
    return ConsentProposal(
        code=code,
        label=label,
        maximum=0.0,
        phone="",
        category="",
        status=ConsentProposalStatus.OPEN,
    )


class ConsentProposalRule(Protocol):
    """A rule a consent proposal must pass. Check returns its problems, or none."""

    def check(self, item: ConsentProposal) -> list[str]: ...


@dataclass
class ConsentProposalMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ConsentProposal) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentProposalCategoryLengthRule:
    max_length: int

    def check(self, item: ConsentProposal) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentProposalPhoneLengthRule:
    max_length: int

    def check(self, item: ConsentProposal) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentProposalRequiredCodeRule:
    message: str

    def check(self, item: ConsentProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentProposalValidator:
    """Runs every rule of a consent proposal."""

    rules: list[ConsentProposalRule]

    def validate(self, item: ConsentProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_proposal_validator() -> ConsentProposalValidator:
    return ConsentProposalValidator(
        rules=[ConsentProposalMaximumRangeRule(min=9.9, max=3845.4), ConsentProposalCategoryLengthRule(max_length=64), ConsentProposalPhoneLengthRule(max_length=32), ConsentProposalRequiredCodeRule(message="consent proposal needs this field")],
    )


@dataclass
class ConsentProposalView:
    """How screens and exports show a consent proposal."""

    code: str
    label: str
    maximum: str
    phone: str
    category: str
    status_label: str


def to_consent_proposal_view(item: ConsentProposal) -> ConsentProposalView:
    return ConsentProposalView(
        code=truncate(item.code, 80),
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        phone=item.phone,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_consent_proposal_views(items: list[ConsentProposal]) -> list[ConsentProposalView]:
    views: list[ConsentProposalView] = []
    for item in items:
        views.append(to_consent_proposal_view(item))
    return views


def sum_consent_proposal_view(view: ConsentProposalView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


def merge_consent_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consent_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_consent_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_consent_proposal_code(code: str) -> str:
    """Puts a consent proposal code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"
