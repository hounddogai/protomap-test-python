"""Incident proposals: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class IncidentProposalStatus(StrEnum):
    """Where a incident proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IncidentProposal:
    """A incident proposal as the incident team keeps it."""

    code: str
    label: str
    schema_version: int
    title: str
    priority: int
    sequence: int
    rate: float
    approved: bool
    batch_size: int
    accuracy: float
    status: IncidentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IncidentProposalStatus) -> bool:
        match self.status:
            case IncidentProposalStatus.PROPOSED:
                match next_:
                    case IncidentProposalStatus.APPROVED:
                        return True
                return False
            case IncidentProposalStatus.APPROVED:
                match next_:
                    case IncidentProposalStatus.REJECTED | IncidentProposalStatus.WITHDRAWN:
                        return True
                return False
            case IncidentProposalStatus.REJECTED:
                return next_ == IncidentProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: IncidentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(float(self.batch_size) - self.accuracy, 2)

    def copy(self) -> IncidentProposal:
        return IncidentProposal(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            title=self.title,
            priority=self.priority,
            sequence=self.sequence,
            rate=self.rate,
            approved=self.approved,
            batch_size=self.batch_size,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_proposal(code: str, label: str) -> IncidentProposal:
    """Starts a incident proposal in status proposed."""
    return IncidentProposal(
        code=code,
        label=label,
        schema_version=0,
        title="",
        priority=0,
        sequence=0,
        rate=0.0,
        approved=False,
        batch_size=0,
        accuracy=0.0,
        status=IncidentProposalStatus.PROPOSED,
    )


class IncidentProposalRule(Protocol):
    """A rule a incident proposal must pass. Check returns its problems, or none."""

    def check(self, item: IncidentProposal) -> list[str]: ...


@dataclass
class IncidentProposalRateRangeRule:
    min: float
    max: float

    def check(self, item: IncidentProposal) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentProposalCodePrefixRule:
    prefix: str

    def check(self, item: IncidentProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentProposalPriorityRangeRule:
    min: int
    max: int

    def check(self, item: IncidentProposal) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class IncidentProposalValidator:
    """Runs every rule of a incident proposal."""

    rules: list[IncidentProposalRule]

    def validate(self, item: IncidentProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_proposal_validator() -> IncidentProposalValidator:
    return IncidentProposalValidator(
        rules=[IncidentProposalRateRangeRule(min=0.9, max=1120.3), IncidentProposalCodePrefixRule(prefix="OPS"), IncidentProposalPriorityRangeRule(min=16, max=64)],
    )


class IncidentProposalModifier(Protocol):
    """One step of the incident proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentProposal, value: float) -> float: ...


@dataclass
class FlaggedIncidentProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentProposalPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: IncidentProposal, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class RoundingIncidentProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentIncidentProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIncidentProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapIncidentProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class IncidentProposalEngine:
    """Runs the incident proposal steps in order and keeps a trace of each."""

    steps: list[IncidentProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentProposal) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_proposal_engine(flags: Registry) -> IncidentProposalEngine:
    return IncidentProposalEngine(
        steps=[FlaggedIncidentProposalAdjuster(flags=flags, flag="incident-proposal-strict", percent=-7.4), IncidentProposalPriorityOffsetAdjuster(weight=0.42), RoundingIncidentProposalAdjuster(step=0.5), PercentIncidentProposalAdjuster(percent=11.4), TieredIncidentProposalAdjuster(bounds=[7096.0, 7674.0], rates=[0.92, 0.97]), CapIncidentProposalAdjuster(cap=21771.0)],
        trace=[],
        floor=0.7,
        ceiling=93949.3,
    )


def classify_incident_proposal(score: float) -> str:
    """Names the band a incident proposal score falls in."""
    if score < 11.9:
        return "medium"
    if score < 26.4:
        return "minimal"
    if score < 32.6:
        return "high"
    if score < 95.2:
        return "elevated"
    return "critical"


def incident_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81222.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81222.0:
            break
        spent += amount
        accepted += 1
    return accepted
