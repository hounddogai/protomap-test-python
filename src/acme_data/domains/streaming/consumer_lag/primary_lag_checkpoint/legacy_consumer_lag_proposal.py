"""Legacy consumer lag proposals: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.digest.rolling_schema_digest import (
    RollingSchemaDigest,
    rolling_schema_digest_bucket,
)
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyConsumerLagProposalStatus(StrEnum):
    """Where a legacy consumer lag proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyConsumerLagProposal:
    """A legacy consumer lag proposal. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    minimum: float
    external_ref: str
    attempts: int
    margin: float
    unit: str
    pinned: bool
    category: str
    status: LegacyConsumerLagProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsumerLagProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyConsumerLagProposalStatus) -> bool:
        match self.status:
            case LegacyConsumerLagProposalStatus.PROPOSED:
                match next_:
                    case LegacyConsumerLagProposalStatus.APPROVED | LegacyConsumerLagProposalStatus.REJECTED:
                        return True
                return False
            case LegacyConsumerLagProposalStatus.APPROVED:
                match next_:
                    case LegacyConsumerLagProposalStatus.REJECTED | LegacyConsumerLagProposalStatus.WITHDRAWN:
                        return True
                return False
            case LegacyConsumerLagProposalStatus.REJECTED:
                match next_:
                    case LegacyConsumerLagProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConsumerLagProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consumer lag proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy consumer lag proposal'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(self.margin + float(self.attempts), 2)

    def copy(self) -> LegacyConsumerLagProposal:
        return LegacyConsumerLagProposal(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            minimum=self.minimum,
            external_ref=self.external_ref,
            attempts=self.attempts,
            margin=self.margin,
            unit=self.unit,
            pinned=self.pinned,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_consumer_lag_proposal(code: str, title: str) -> LegacyConsumerLagProposal:
    """Starts a legacy consumer lag proposal in status proposed."""
    return LegacyConsumerLagProposal(
        code=code,
        title=title,
        attributes={},
        minimum=0.0,
        external_ref="",
        attempts=0,
        margin=0.0,
        unit="",
        pinned=False,
        category="",
        status=LegacyConsumerLagProposalStatus.PROPOSED,
    )


class LegacyConsumerLagProposalRule(Protocol):
    """A rule a legacy consumer lag proposal must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsumerLagProposal) -> list[str]: ...


@dataclass
class LegacyConsumerLagProposalCodeLengthRule:
    max_length: int

    def check(self, item: LegacyConsumerLagProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConsumerLagProposalMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyConsumerLagProposal) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyConsumerLagProposalUnitLengthRule:
    max_length: int

    def check(self, item: LegacyConsumerLagProposal) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConsumerLagProposalAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyConsumerLagProposal) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LegacyConsumerLagProposalValidator:
    """Runs every rule of a legacy consumer lag proposal."""

    rules: list[LegacyConsumerLagProposalRule]

    def validate(self, item: LegacyConsumerLagProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyConsumerLagProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsumerLagProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consumer_lag_proposal_validator() -> LegacyConsumerLagProposalValidator:
    return LegacyConsumerLagProposalValidator(
        rules=[LegacyConsumerLagProposalCodeLengthRule(max_length=86400), LegacyConsumerLagProposalMarginRangeRule(min=7.4, max=1083.4), LegacyConsumerLagProposalUnitLengthRule(max_length=16), LegacyConsumerLagProposalAttemptsRangeRule(min=120, max=120)],
    )


def legacy_consumer_lag_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55596.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55596.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_consumer_lag_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-consumer-lag-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_consumer_lag_proposal_code(code: str) -> str:
    """Puts a legacy consumer lag proposal code in its canonical LCLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCLP-"):
        return clean
    return f"LCLP-{clean.replace(' ', '-')}"


def summarize_rolling_schema_digests_for_proposal(items: list[RollingSchemaDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_legacy_consumer_lag_proposals_from_digest(
    items: list[RollingSchemaDigest],
) -> list[LegacyConsumerLagProposal]:
    out: list[LegacyConsumerLagProposal] = []
    for item in items:
        derived = new_legacy_consumer_lag_proposal(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_legacy_consumer_lag_proposal(item: LegacyConsumerLagProposal) -> str:
    return rolling_schema_digest_bucket(item.adjusted_volume())
