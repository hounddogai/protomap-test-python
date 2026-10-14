"""Check run proposals: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CheckRunProposalStatus(StrEnum):
    """Where a check run proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CheckRunProposal:
    """One check run proposal, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    owner_team: str
    unit: str
    sequence: int
    category: str
    external_ref: str
    row_count: int
    updated_at: int
    region: str
    status: CheckRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CheckRunProposalStatus) -> bool:
        match self.status:
            case CheckRunProposalStatus.OPEN:
                match next_:
                    case CheckRunProposalStatus.IN_REVIEW | CheckRunProposalStatus.REOPENED:
                        return True
                return False
            case CheckRunProposalStatus.IN_REVIEW:
                return next_ == CheckRunProposalStatus.RESOLVED or next_ == CheckRunProposalStatus.ARCHIVED
            case CheckRunProposalStatus.RESOLVED:
                match next_:
                    case CheckRunProposalStatus.REOPENED | CheckRunProposalStatus.ARCHIVED:
                        return True
                return False
            case CheckRunProposalStatus.REOPENED:
                return next_ == CheckRunProposalStatus.ARCHIVED
        return False

    def move_to(self, next_: CheckRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_load(self) -> float:
        return round(float(self.updated_at) + float(self.sequence), 2)

    def copy(self) -> CheckRunProposal:
        return CheckRunProposal(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            owner_team=self.owner_team,
            unit=self.unit,
            sequence=self.sequence,
            category=self.category,
            external_ref=self.external_ref,
            row_count=self.row_count,
            updated_at=self.updated_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_check_run_proposal(code: str, name: str) -> CheckRunProposal:
    """Starts a check run proposal in status open."""
    return CheckRunProposal(
        code=code,
        name=name,
        sample_rate=0.0,
        owner_team="",
        unit="",
        sequence=0,
        category="",
        external_ref="",
        row_count=0,
        updated_at=0,
        region="",
        status=CheckRunProposalStatus.OPEN,
    )


class CheckRunProposalRule(Protocol):
    """A rule a check run proposal must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunProposal) -> list[str]: ...


@dataclass
class CheckRunProposalNameLengthRule:
    max_length: int

    def check(self, item: CheckRunProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunProposalRequiredNameRule:
    message: str

    def check(self, item: CheckRunProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunProposalUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunProposal) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunProposalSequenceRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunProposal) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class CheckRunProposalSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunProposal) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class CheckRunProposalRequiredUnitRule:
    message: str

    def check(self, item: CheckRunProposal) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunProposalValidator:
    """Runs every rule of a check run proposal."""

    rules: list[CheckRunProposalRule]

    def validate(self, item: CheckRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_proposal_validator() -> CheckRunProposalValidator:
    return CheckRunProposalValidator(
        rules=[CheckRunProposalNameLengthRule(max_length=80), CheckRunProposalRequiredNameRule(message="check run proposal needs an entry"), CheckRunProposalUpdatedAtRangeRule(min=16, max=120), CheckRunProposalSequenceRangeRule(min=255, max=86400), CheckRunProposalSampleRateRangeRule(min=9.5, max=2383.7), CheckRunProposalRequiredUnitRule(message="check run proposal needs this field")],
    )


class CheckRunProposalModifier(Protocol):
    """One step of the check run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunProposal, value: float) -> float: ...


@dataclass
class CapCheckRunProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CheckRunProposalRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: CheckRunProposal, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class RoundingCheckRunProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCheckRunProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamCheckRunProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CheckRunProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CheckRunProposalEngine:
    """Runs the check run proposal steps in order and keeps a trace of each."""

    steps: list[CheckRunProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunProposal) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[CheckRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_proposal_engine(flags: Registry) -> CheckRunProposalEngine:
    return CheckRunProposalEngine(
        steps=[CapCheckRunProposalAdjuster(cap=21392.0), CheckRunProposalRowCountOffsetAdjuster(weight=1.64), RoundingCheckRunProposalAdjuster(step=1.0), FlaggedCheckRunProposalAdjuster(flags=flags, flag="check-run-proposal-lenient", percent=-3.3), OwnerTeamCheckRunProposalAdjuster(factors={"east": 1.25, "central": 1.24})],
        trace=[],
        floor=1.3,
        ceiling=12531.1,
    )


def check_run_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def check_run_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72590.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72590.0:
            break
        spent += amount
        accepted += 1
    return accepted
