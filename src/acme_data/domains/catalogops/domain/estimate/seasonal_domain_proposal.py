"""Seasonal domain proposals: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalDomainProposalStatus(StrEnum):
    """Where a seasonal domain proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalDomainProposal:
    """The record of a seasonal domain proposal and its current status."""

    code: str
    name: str
    priority: int
    maximum: float
    sequence: int
    floor_value: float
    drift: float
    status: SeasonalDomainProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDomainProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDomainProposalStatus) -> bool:
        match self.status:
            case SeasonalDomainProposalStatus.REQUESTED:
                match next_:
                    case SeasonalDomainProposalStatus.REVOKED:
                        return True
                return False
            case SeasonalDomainProposalStatus.GRANTED:
                match next_:
                    case SeasonalDomainProposalStatus.REVOKED | SeasonalDomainProposalStatus.EXPIRED:
                        return True
                return False
            case SeasonalDomainProposalStatus.REVOKED:
                match next_:
                    case SeasonalDomainProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDomainProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal domain proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(self.maximum - float(self.sequence), 2)

    def copy(self) -> SeasonalDomainProposal:
        return SeasonalDomainProposal(
            code=self.code,
            name=self.name,
            priority=self.priority,
            maximum=self.maximum,
            sequence=self.sequence,
            floor_value=self.floor_value,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_domain_proposal(code: str, name: str) -> SeasonalDomainProposal:
    """Starts a seasonal domain proposal in status requested."""
    return SeasonalDomainProposal(
        code=code,
        name=name,
        priority=0,
        maximum=0.0,
        sequence=0,
        floor_value=0.0,
        drift=0.0,
        status=SeasonalDomainProposalStatus.REQUESTED,
    )


class SeasonalDomainProposalRule(Protocol):
    """A rule a seasonal domain proposal must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDomainProposal) -> list[str]: ...


@dataclass
class SeasonalDomainProposalSequenceRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDomainProposal) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDomainProposalCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalDomainProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalDomainProposalRequiredCodeRule:
    message: str

    def check(self, item: SeasonalDomainProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDomainProposalValidator:
    """Runs every rule of a seasonal domain proposal."""

    rules: list[SeasonalDomainProposalRule]

    def validate(self, item: SeasonalDomainProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDomainProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDomainProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_domain_proposal_validator() -> SeasonalDomainProposalValidator:
    return SeasonalDomainProposalValidator(
        rules=[SeasonalDomainProposalSequenceRangeRule(min=32, max=255), SeasonalDomainProposalCodePrefixRule(prefix="OPS"), SeasonalDomainProposalRequiredCodeRule(message="seasonal domain proposal needs this field")],
    )


@dataclass
class SeasonalDomainProposalView:
    """How screens and exports show a seasonal domain proposal."""

    code_text: str
    name: str
    priority: str
    maximum_text: str
    sequence: str
    floor_value: str
    drift: str
    status_label: str


def to_seasonal_domain_proposal_view(item: SeasonalDomainProposal) -> SeasonalDomainProposalView:
    return SeasonalDomainProposalView(
        code_text=truncate(item.code, 80),
        name=item.name,
        priority=str(item.priority),
        maximum_text=format(item.maximum, ".2f"),
        sequence=str(item.sequence),
        floor_value=format(item.floor_value, ".2f"),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_domain_proposal_views(items: list[SeasonalDomainProposal]) -> list[SeasonalDomainProposalView]:
    views: list[SeasonalDomainProposalView] = []
    for item in items:
        views.append(to_seasonal_domain_proposal_view(item))
    return views


def sum_seasonal_domain_proposal_view(view: SeasonalDomainProposalView) -> float:
    parsed_priority = int(view.priority)
    parsed_maximum = float(view.maximum_text)
    parsed_sequence = int(view.sequence)
    return float(parsed_priority) + parsed_maximum + float(parsed_sequence)


def seasonal_domain_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_seasonal_domain_proposal(score: float) -> str:
    """Names the band a seasonal domain proposal score falls in."""
    if score < 22.2:
        return "critical"
    if score < 64.7:
        return "elevated"
    if score < 77.4:
        return "high"
    if score < 99.6:
        return "low"
    return "ok"


def seasonal_domain_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_seasonal_domain_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-domain-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
