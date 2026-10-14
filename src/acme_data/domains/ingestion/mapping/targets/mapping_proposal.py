"""Mapping proposals: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.ledger.primary_throttle_ledger import (
    PrimaryThrottleLedger,
    primary_throttle_ledger_weight,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class MappingProposalStatus(StrEnum):
    """Where a mapping proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MappingProposal:
    """A mapping proposal as the mapping team keeps it."""

    code: str
    title: str
    contact_email: str
    window_days: int
    name: str
    owner_team: str
    status: MappingProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MappingProposalStatus) -> bool:
        match self.status:
            case MappingProposalStatus.OPEN:
                match next_:
                    case MappingProposalStatus.REOPENED:
                        return True
                return False
            case MappingProposalStatus.IN_REVIEW:
                return next_ == MappingProposalStatus.REOPENED or next_ == MappingProposalStatus.ARCHIVED
            case MappingProposalStatus.RESOLVED:
                return next_ == MappingProposalStatus.REOPENED
            case MappingProposalStatus.REOPENED:
                match next_:
                    case MappingProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'mapping proposal'} {self.code}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> MappingProposal:
        return MappingProposal(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            window_days=self.window_days,
            name=self.name,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_mapping_proposal(code: str, title: str) -> MappingProposal:
    """Starts a mapping proposal in status open."""
    return MappingProposal(
        code=code,
        title=title,
        contact_email="",
        window_days=0,
        name="",
        owner_team="",
        status=MappingProposalStatus.OPEN,
    )


class MappingProposalRule(Protocol):
    """A rule a mapping proposal must pass. Check returns its problems, or none."""

    def check(self, item: MappingProposal) -> list[str]: ...


@dataclass
class MappingProposalNameLengthRule:
    max_length: int

    def check(self, item: MappingProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingProposalCodePrefixRule:
    prefix: str

    def check(self, item: MappingProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingProposalContactEmailLengthRule:
    max_length: int

    def check(self, item: MappingProposal) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingProposalTitleLengthRule:
    max_length: int

    def check(self, item: MappingProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingProposalWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: MappingProposal) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class MappingProposalRequiredNameRule:
    message: str

    def check(self, item: MappingProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingProposalValidator:
    """Runs every rule of a mapping proposal."""

    rules: list[MappingProposalRule]

    def validate(self, item: MappingProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_proposal_validator() -> MappingProposalValidator:
    return MappingProposalValidator(
        rules=[MappingProposalNameLengthRule(max_length=32), MappingProposalCodePrefixRule(prefix="ACM"), MappingProposalContactEmailLengthRule(max_length=16), MappingProposalTitleLengthRule(max_length=80), MappingProposalWindowDaysRangeRule(min=80, max=3600), MappingProposalRequiredNameRule(message="mapping proposal needs this field")],
    )


def mapping_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def mapping_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def mapping_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30030.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30030.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_throttle_ledgers_for_proposal(items: list[PrimaryThrottleLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_mapping_proposals_from_ledger(items: list[PrimaryThrottleLedger]) -> list[MappingProposal]:
    out: list[MappingProposal] = []
    for item in items:
        derived = new_mapping_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_mapping_proposal(item: MappingProposal) -> float:
    return primary_throttle_ledger_weight(1, True)
