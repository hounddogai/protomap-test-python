"""Retention proposals: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.adjustment.fallback_access_request_preference import (
    FallbackAccessRequestPreference,
    classify_fallback_access_request_preference,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RetentionProposalStatus(StrEnum):
    """Where a retention proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RetentionProposal:
    """A retention proposal as the retention team keeps it."""

    code: str
    label: str
    column: str
    owner_team: str
    drift: float
    locale: str
    row_count: int
    margin: float
    ratio: float
    segment: str
    status: RetentionProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionProposalStatus) -> bool:
        match self.status:
            case RetentionProposalStatus.CREATED:
                match next_:
                    case RetentionProposalStatus.RETIRED:
                        return True
                return False
            case RetentionProposalStatus.VALIDATED:
                return next_ == RetentionProposalStatus.PUBLISHED or next_ == RetentionProposalStatus.RETIRED
            case RetentionProposalStatus.PUBLISHED:
                return next_ == RetentionProposalStatus.RETIRED
        return False

    def move_to(self, next_: RetentionProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(float(self.row_count) - self.drift, 2)

    def copy(self) -> RetentionProposal:
        return RetentionProposal(
            code=self.code,
            label=self.label,
            column=self.column,
            owner_team=self.owner_team,
            drift=self.drift,
            locale=self.locale,
            row_count=self.row_count,
            margin=self.margin,
            ratio=self.ratio,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_retention_proposal(code: str, label: str) -> RetentionProposal:
    """Starts a retention proposal in status created."""
    return RetentionProposal(
        code=code,
        label=label,
        column="",
        owner_team="",
        drift=0.0,
        locale="",
        row_count=0,
        margin=0.0,
        ratio=0.0,
        segment="",
        status=RetentionProposalStatus.CREATED,
    )


class RetentionProposalRule(Protocol):
    """A rule a retention proposal must pass. Check returns its problems, or none."""

    def check(self, item: RetentionProposal) -> list[str]: ...


@dataclass
class RetentionProposalAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RetentionProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class RetentionProposalRequiredColumnRule:
    message: str

    def check(self, item: RetentionProposal) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionProposalCodeLengthRule:
    max_length: int

    def check(self, item: RetentionProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionProposalCodePrefixRule:
    prefix: str

    def check(self, item: RetentionProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionProposalRequiredLabelRule:
    message: str

    def check(self, item: RetentionProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionProposalValidator:
    """Runs every rule of a retention proposal."""

    rules: list[RetentionProposalRule]

    def validate(self, item: RetentionProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_proposal_validator() -> RetentionProposalValidator:
    return RetentionProposalValidator(
        rules=[RetentionProposalAllowedCodeRule(allowed=["scheduled", "primary"]), RetentionProposalRequiredColumnRule(message="retention proposal needs an entry"), RetentionProposalCodeLengthRule(max_length=80), RetentionProposalCodePrefixRule(prefix="X"), RetentionProposalRequiredLabelRule(message="retention proposal needs a value")],
    )


class RetentionProposalAdjuster(Protocol):
    """One step of the retention proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionProposal, value: float) -> float: ...


@dataclass
class RoundingRetentionProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRetentionProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRetentionProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamRetentionProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RetentionProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RetentionProposalRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: RetentionProposal, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class RetentionProposalEngine:
    """Runs the retention proposal steps in order and keeps a trace of each."""

    steps: list[RetentionProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionProposal) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_proposal_engine() -> RetentionProposalEngine:
    return RetentionProposalEngine(
        steps=[RoundingRetentionProposalAdjuster(step=5.0), CapRetentionProposalAdjuster(cap=17493.0), PercentRetentionProposalAdjuster(percent=-0.8), OwnerTeamRetentionProposalAdjuster(factors={"south": 1.2}), RetentionProposalRatioOffsetAdjuster(weight=1.52)],
        trace=[],
        floor=0.9,
        ceiling=68501.8,
    )


def classify_retention_proposal(score: float) -> str:
    """Names the band a retention proposal score falls in."""
    if score < 6.7:
        return "elevated"
    if score < 16.0:
        return "high"
    if score < 96.3:
        return "medium"
    return "watch"


def merge_retention_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_retention_proposal_code(code: str) -> str:
    """Puts a retention proposal code in its canonical RP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RP-"):
        return clean
    return f"RP-{clean.replace(' ', '-')}"


def retention_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48839.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48839.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_access_request_preferences_for_proposal(
    items: list[FallbackAccessRequestPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_retention_proposals_from_preference(
    items: list[FallbackAccessRequestPreference],
) -> list[RetentionProposal]:
    out: list[RetentionProposal] = []
    for item in items:
        derived = new_retention_proposal(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_retention_proposal(item: RetentionProposal) -> str:
    return classify_fallback_access_request_preference(item.effective_exposure())
