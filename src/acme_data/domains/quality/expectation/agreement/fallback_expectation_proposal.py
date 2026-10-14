"""Fallback expectation proposals: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackExpectationProposalStatus(StrEnum):
    """Where a fallback expectation proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackExpectationProposal:
    """The record of a fallback expectation proposal and its current status."""

    code: str
    name: str
    ratio: float
    window_days: int
    sample_rate: float
    priority: int
    grace_days: int
    row_count: int
    version: int
    status: FallbackExpectationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExpectationProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackExpectationProposalStatus) -> bool:
        match self.status:
            case FallbackExpectationProposalStatus.IDLE:
                return next_ == FallbackExpectationProposalStatus.WARMING or next_ == FallbackExpectationProposalStatus.DRAINING
            case FallbackExpectationProposalStatus.WARMING:
                return next_ == FallbackExpectationProposalStatus.DRAINING
            case FallbackExpectationProposalStatus.READY:
                match next_:
                    case FallbackExpectationProposalStatus.DRAINING | FallbackExpectationProposalStatus.STOPPED:
                        return True
                return False
            case FallbackExpectationProposalStatus.DRAINING:
                return next_ == FallbackExpectationProposalStatus.STOPPED
        return False

    def move_to(self, next_: FallbackExpectationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback expectation proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(float(self.priority) * self.ratio, 2)

    def copy(self) -> FallbackExpectationProposal:
        return FallbackExpectationProposal(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            window_days=self.window_days,
            sample_rate=self.sample_rate,
            priority=self.priority,
            grace_days=self.grace_days,
            row_count=self.row_count,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_expectation_proposal(code: str, name: str) -> FallbackExpectationProposal:
    """Starts a fallback expectation proposal in status idle."""
    return FallbackExpectationProposal(
        code=code,
        name=name,
        ratio=0.0,
        window_days=0,
        sample_rate=0.0,
        priority=0,
        grace_days=0,
        row_count=0,
        version=0,
        status=FallbackExpectationProposalStatus.IDLE,
    )


class FallbackExpectationProposalRule(Protocol):
    """A rule a fallback expectation proposal must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExpectationProposal) -> list[str]: ...


@dataclass
class FallbackExpectationProposalPriorityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExpectationProposal) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackExpectationProposalAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackExpectationProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class FallbackExpectationProposalWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExpectationProposal) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackExpectationProposalValidator:
    """Runs every rule of a fallback expectation proposal."""

    rules: list[FallbackExpectationProposalRule]

    def validate(self, item: FallbackExpectationProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackExpectationProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExpectationProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_expectation_proposal_validator() -> FallbackExpectationProposalValidator:
    return FallbackExpectationProposalValidator(
        rules=[FallbackExpectationProposalPriorityRangeRule(min=80, max=3600), FallbackExpectationProposalAllowedCodeRule(allowed=[]), FallbackExpectationProposalWindowDaysRangeRule(min=255, max=86400)],
    )


@dataclass
class FallbackExpectationProposalReport:
    """Totals of fallback expectation proposals by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_expectation_proposal_report(
    title: str,
    items: list[FallbackExpectationProposal],
    clock: Clock,
) -> FallbackExpectationProposalReport:
    groups: dict[str, list[FallbackExpectationProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackExpectationProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return FallbackExpectationProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_fallback_expectation_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-expectation-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_expectation_proposal_code(code: str) -> str:
    """Puts a fallback expectation proposal code in its canonical FEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FEP-"):
        return clean
    return f"FEP-{clean.replace(' ', '-')}"


def fallback_expectation_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
