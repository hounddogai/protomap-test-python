"""Global retention proposals: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalRetentionProposalStatus(StrEnum):
    """Where a global retention proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalRetentionProposal:
    """A global retention proposal. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    capacity: int
    archived: bool
    country: str
    feature_name: str
    status: GlobalRetentionProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRetentionProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalRetentionProposalStatus) -> bool:
        match self.status:
            case GlobalRetentionProposalStatus.IDLE:
                return next_ == GlobalRetentionProposalStatus.STOPPED
            case GlobalRetentionProposalStatus.WARMING:
                return next_ == GlobalRetentionProposalStatus.DRAINING
            case GlobalRetentionProposalStatus.READY:
                match next_:
                    case GlobalRetentionProposalStatus.DRAINING:
                        return True
                return False
            case GlobalRetentionProposalStatus.DRAINING:
                match next_:
                    case GlobalRetentionProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalRetentionProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global retention proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'global retention proposal'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.created_at) * float(self.capacity), 2)

    def copy(self) -> GlobalRetentionProposal:
        return GlobalRetentionProposal(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            capacity=self.capacity,
            archived=self.archived,
            country=self.country,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_retention_proposal(code: str, name: str) -> GlobalRetentionProposal:
    """Starts a global retention proposal in status idle."""
    return GlobalRetentionProposal(
        code=code,
        name=name,
        created_at=0,
        capacity=0,
        archived=False,
        country="",
        feature_name="",
        status=GlobalRetentionProposalStatus.IDLE,
    )


class GlobalRetentionProposalRule(Protocol):
    """A rule a global retention proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRetentionProposal) -> list[str]: ...


@dataclass
class GlobalRetentionProposalArchivedGuardRule:
    limit: int

    def check(self, item: GlobalRetentionProposal) -> list[str]:
        if item.archived and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlobalRetentionProposalRequiredCountryRule:
    message: str

    def check(self, item: GlobalRetentionProposal) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRetentionProposalRequiredNameRule:
    message: str

    def check(self, item: GlobalRetentionProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRetentionProposalRequiredCodeRule:
    message: str

    def check(self, item: GlobalRetentionProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRetentionProposalValidator:
    """Runs every rule of a global retention proposal."""

    rules: list[GlobalRetentionProposalRule]

    def validate(self, item: GlobalRetentionProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalRetentionProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRetentionProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_retention_proposal_validator() -> GlobalRetentionProposalValidator:
    return GlobalRetentionProposalValidator(
        rules=[GlobalRetentionProposalArchivedGuardRule(limit=255), GlobalRetentionProposalRequiredCountryRule(message="global retention proposal needs a value"), GlobalRetentionProposalRequiredNameRule(message="global retention proposal needs this field"), GlobalRetentionProposalRequiredCodeRule(message="global retention proposal needs a value")],
    )


class GlobalRetentionProposalFactor(Protocol):
    """One step of the global retention proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRetentionProposal, value: float) -> float: ...


@dataclass
class CountryGlobalRetentionProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlobalRetentionProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalRetentionProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalRetentionProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalRetentionProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalRetentionProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalRetentionProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalRetentionProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalRetentionProposalEngine:
    """Runs the global retention proposal steps in order and keeps a trace of each."""

    steps: list[GlobalRetentionProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalRetentionProposal) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[GlobalRetentionProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_retention_proposal_engine(flags: Registry) -> GlobalRetentionProposalEngine:
    return GlobalRetentionProposalEngine(
        steps=[CountryGlobalRetentionProposalAdjuster(factors={"east": 0.94, "west": 0.73}), FlaggedGlobalRetentionProposalAdjuster(flags=flags, flag="global-retention-proposal-global", percent=9.2), TieredGlobalRetentionProposalAdjuster(bounds=[3968.0, 6395.0, 6927.0], rates=[0.94, 0.93, 1.12]), RoundingGlobalRetentionProposalAdjuster(step=5.0)],
        trace=[],
        floor=3.9,
        ceiling=64405.2,
    )


@dataclass
class GlobalRetentionProposalReport:
    """Totals of global retention proposals by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_global_retention_proposal_report(
    title: str,
    items: list[GlobalRetentionProposal],
    clock: Clock,
) -> GlobalRetentionProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalRetentionProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_retention_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79907.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79907.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_retention_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
