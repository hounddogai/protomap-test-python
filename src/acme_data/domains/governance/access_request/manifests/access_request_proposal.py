"""Access request proposals: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class AccessRequestProposalStatus(StrEnum):
    """Where a access request proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AccessRequestProposal:
    """A access request proposal as the access request team keeps it."""

    code: str
    name: str
    contact_email: str
    label: str
    unit: str
    priority: int
    budget: float
    retries: int
    version: int
    limit: int
    weight: float
    status: AccessRequestProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestProposalStatus) -> bool:
        match self.status:
            case AccessRequestProposalStatus.IDLE:
                match next_:
                    case AccessRequestProposalStatus.WARMING:
                        return True
                return False
            case AccessRequestProposalStatus.WARMING:
                match next_:
                    case AccessRequestProposalStatus.DRAINING:
                        return True
                return False
            case AccessRequestProposalStatus.READY:
                return next_ == AccessRequestProposalStatus.DRAINING or next_ == AccessRequestProposalStatus.STOPPED
            case AccessRequestProposalStatus.DRAINING:
                match next_:
                    case AccessRequestProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(float(self.priority) * float(self.version), 2)

    def copy(self) -> AccessRequestProposal:
        return AccessRequestProposal(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            label=self.label,
            unit=self.unit,
            priority=self.priority,
            budget=self.budget,
            retries=self.retries,
            version=self.version,
            limit=self.limit,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_access_request_proposal(code: str, name: str) -> AccessRequestProposal:
    """Starts a access request proposal in status idle."""
    return AccessRequestProposal(
        code=code,
        name=name,
        contact_email="",
        label="",
        unit="",
        priority=0,
        budget=0.0,
        retries=0,
        version=0,
        limit=0,
        weight=0.0,
        status=AccessRequestProposalStatus.IDLE,
    )


class AccessRequestProposalRule(Protocol):
    """A rule a access request proposal must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestProposal) -> list[str]: ...


@dataclass
class AccessRequestProposalNameLengthRule:
    max_length: int

    def check(self, item: AccessRequestProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestProposalVersionRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestProposal) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestProposalBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestProposal) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestProposalRequiredContactEmailRule:
    message: str

    def check(self, item: AccessRequestProposal) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestProposalRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestProposalAllowedUnitRule:
    allowed: list[str]

    def check(self, item: AccessRequestProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is not allowed"]
        return []


@dataclass
class AccessRequestProposalValidator:
    """Runs every rule of a access request proposal."""

    rules: list[AccessRequestProposalRule]

    def validate(self, item: AccessRequestProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_proposal_validator() -> AccessRequestProposalValidator:
    return AccessRequestProposalValidator(
        rules=[AccessRequestProposalNameLengthRule(max_length=32), AccessRequestProposalVersionRangeRule(min=1000, max=3600), AccessRequestProposalBudgetRangeRule(min=5.8, max=1516.7), AccessRequestProposalRequiredContactEmailRule(message="access request proposal needs a value"), AccessRequestProposalRequiredCodeRule(message="access request proposal needs a value"), AccessRequestProposalAllowedUnitRule(allowed=[])],
    )


def access_request_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_access_request_proposal_code(code: str) -> str:
    """Puts a access request proposal code in its canonical ARP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARP-"):
        return clean
    return f"ARP-{clean.replace(' ', '-')}"


def classify_access_request_proposal(score: float) -> str:
    """Names the band a access request proposal score falls in."""
    if score < 13.6:
        return "elevated"
    if score < 68.3:
        return "high"
    if score < 73.0:
        return "watch"
    return "critical"


def merge_access_request_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
