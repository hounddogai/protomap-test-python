"""Global expectation proposals: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_agreement.adaptive_expectation_milestone import (
    adaptive_expectation_milestone_weight,
)
from acme_data.domains.quality.expectation.expectation_agreement.expectation_bundle import ExpectationBundle
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class GlobalExpectationProposalStatus(StrEnum):
    """Where a global expectation proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalExpectationProposal:
    """One global expectation proposal, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    capacity: int
    retries: int
    limit: int
    ends_at: int
    phone: str
    bytes_scanned: int
    channel: str
    status: GlobalExpectationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExpectationProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalExpectationProposalStatus) -> bool:
        match self.status:
            case GlobalExpectationProposalStatus.NEW:
                match next_:
                    case GlobalExpectationProposalStatus.FAILED:
                        return True
                return False
            case GlobalExpectationProposalStatus.QUEUED:
                match next_:
                    case GlobalExpectationProposalStatus.RUNNING:
                        return True
                return False
            case GlobalExpectationProposalStatus.RUNNING:
                match next_:
                    case GlobalExpectationProposalStatus.DONE | GlobalExpectationProposalStatus.FAILED:
                        return True
                return False
            case GlobalExpectationProposalStatus.DONE:
                return next_ == GlobalExpectationProposalStatus.FAILED
        return False

    def move_to(self, next_: GlobalExpectationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global expectation proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'global expectation proposal'} {self.code}"

    def effective_value(self) -> float:
        return round(self.score * float(self.bytes_scanned), 2)

    def copy(self) -> GlobalExpectationProposal:
        return GlobalExpectationProposal(
            code=self.code,
            title=self.title,
            score=self.score,
            capacity=self.capacity,
            retries=self.retries,
            limit=self.limit,
            ends_at=self.ends_at,
            phone=self.phone,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_expectation_proposal(code: str, title: str) -> GlobalExpectationProposal:
    """Starts a global expectation proposal in status new."""
    return GlobalExpectationProposal(
        code=code,
        title=title,
        score=0.0,
        capacity=0,
        retries=0,
        limit=0,
        ends_at=0,
        phone="",
        bytes_scanned=0,
        channel="",
        status=GlobalExpectationProposalStatus.NEW,
    )


class GlobalExpectationProposalRule(Protocol):
    """A rule a global expectation proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExpectationProposal) -> list[str]: ...


@dataclass
class GlobalExpectationProposalRequiredPhoneRule:
    message: str

    def check(self, item: GlobalExpectationProposal) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExpectationProposalCapacityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalExpectationProposal) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class GlobalExpectationProposalLimitRangeRule:
    min: int
    max: int

    def check(self, item: GlobalExpectationProposal) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalExpectationProposalRequiredChannelRule:
    message: str

    def check(self, item: GlobalExpectationProposal) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExpectationProposalValidator:
    """Runs every rule of a global expectation proposal."""

    rules: list[GlobalExpectationProposalRule]

    def validate(self, item: GlobalExpectationProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalExpectationProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExpectationProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_expectation_proposal_validator() -> GlobalExpectationProposalValidator:
    return GlobalExpectationProposalValidator(
        rules=[GlobalExpectationProposalRequiredPhoneRule(message="global expectation proposal needs a value"), GlobalExpectationProposalCapacityRangeRule(min=32, max=86400), GlobalExpectationProposalLimitRangeRule(min=3600, max=86400), GlobalExpectationProposalRequiredChannelRule(message="global expectation proposal needs an entry")],
    )


class GlobalExpectationProposalStep(Protocol):
    """One step of the global expectation proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExpectationProposal, value: float) -> float: ...


@dataclass
class PercentGlobalExpectationProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalExpectationProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalExpectationProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExpectationProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalExpectationProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalExpectationProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalExpectationProposalEngine:
    """Runs the global expectation proposal steps in order and keeps a trace of each."""

    steps: list[GlobalExpectationProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalExpectationProposal) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[GlobalExpectationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_expectation_proposal_engine() -> GlobalExpectationProposalEngine:
    return GlobalExpectationProposalEngine(
        steps=[PercentGlobalExpectationProposalAdjuster(percent=15.5), CapGlobalExpectationProposalAdjuster(cap=7540.0), TieredGlobalExpectationProposalAdjuster(bounds=[3743.0, 6396.0, 9038.0], rates=[0.85, 0.92, 1.18])],
        trace=[],
        floor=2.3,
        ceiling=67782.3,
    )


def global_expectation_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_expectation_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_global_expectation_proposal_code(code: str) -> str:
    """Puts a global expectation proposal code in its canonical GEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEP-"):
        return clean
    return f"GEP-{clean.replace(' ', '-')}"


def global_expectation_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_expectation_bundles_for_proposal(items: list[ExpectationBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_global_expectation_proposals_from_bundle(
    items: list[ExpectationBundle],
) -> list[GlobalExpectationProposal]:
    out: list[GlobalExpectationProposal] = []
    for item in items:
        derived = new_global_expectation_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_global_expectation_proposal(item: GlobalExpectationProposal) -> float:
    return adaptive_expectation_milestone_weight(5, True)
