"""Weighted glossary term proposals: the record, its validation rules, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.milestone.global_glossary_term_milestone import (
    GlobalGlossaryTermMilestone,
)
from acme_data.domains.catalogops.glossary_term.milestone.weighted_glossary_term_quota import (
    weighted_glossary_term_quota_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedGlossaryTermProposalStatus(StrEnum):
    """Where a weighted glossary term proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedGlossaryTermProposal:
    """A weighted glossary term proposal as the glossary term team keeps it."""

    code: str
    name: str
    margin: float
    version: int
    null_ratio: float
    region: str
    window_days: int
    status: WeightedGlossaryTermProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGlossaryTermProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedGlossaryTermProposalStatus) -> bool:
        match self.status:
            case WeightedGlossaryTermProposalStatus.PLANNED:
                match next_:
                    case WeightedGlossaryTermProposalStatus.IN_PROGRESS:
                        return True
                return False
            case WeightedGlossaryTermProposalStatus.SCHEDULED:
                match next_:
                    case WeightedGlossaryTermProposalStatus.COMPLETED:
                        return True
                return False
            case WeightedGlossaryTermProposalStatus.IN_PROGRESS:
                return next_ == WeightedGlossaryTermProposalStatus.CANCELLED
            case WeightedGlossaryTermProposalStatus.COMPLETED:
                return next_ == WeightedGlossaryTermProposalStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedGlossaryTermProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted glossary term proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'weighted glossary term proposal'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.window_days) - float(self.version), 2)

    def copy(self) -> WeightedGlossaryTermProposal:
        return WeightedGlossaryTermProposal(
            code=self.code,
            name=self.name,
            margin=self.margin,
            version=self.version,
            null_ratio=self.null_ratio,
            region=self.region,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_glossary_term_proposal(code: str, name: str) -> WeightedGlossaryTermProposal:
    """Starts a weighted glossary term proposal in status planned."""
    return WeightedGlossaryTermProposal(
        code=code,
        name=name,
        margin=0.0,
        version=0,
        null_ratio=0.0,
        region="",
        window_days=0,
        status=WeightedGlossaryTermProposalStatus.PLANNED,
    )


class WeightedGlossaryTermProposalRule(Protocol):
    """A rule a weighted glossary term proposal must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGlossaryTermProposal) -> list[str]: ...


@dataclass
class WeightedGlossaryTermProposalRequiredCodeRule:
    message: str

    def check(self, item: WeightedGlossaryTermProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGlossaryTermProposalRequiredRegionRule:
    message: str

    def check(self, item: WeightedGlossaryTermProposal) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGlossaryTermProposalWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGlossaryTermProposal) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class WeightedGlossaryTermProposalValidator:
    """Runs every rule of a weighted glossary term proposal."""

    rules: list[WeightedGlossaryTermProposalRule]

    def validate(self, item: WeightedGlossaryTermProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedGlossaryTermProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGlossaryTermProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_glossary_term_proposal_validator() -> WeightedGlossaryTermProposalValidator:
    return WeightedGlossaryTermProposalValidator(
        rules=[WeightedGlossaryTermProposalRequiredCodeRule(message="weighted glossary term proposal needs this field"), WeightedGlossaryTermProposalRequiredRegionRule(message="weighted glossary term proposal needs a value"), WeightedGlossaryTermProposalWindowDaysRangeRule(min=16, max=64)],
    )


class WeightedGlossaryTermProposalModifier(Protocol):
    """One step of the weighted glossary term proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGlossaryTermProposal, value: float) -> float: ...


@dataclass
class FlaggedWeightedGlossaryTermProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedGlossaryTermProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedGlossaryTermProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedGlossaryTermProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedGlossaryTermProposalNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: WeightedGlossaryTermProposal, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumWeightedGlossaryTermProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedGlossaryTermProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedGlossaryTermProposalEngine:
    """Runs the weighted glossary term proposal steps in order and keeps a trace of each."""

    steps: list[WeightedGlossaryTermProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedGlossaryTermProposal) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedGlossaryTermProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_glossary_term_proposal_engine(flags: Registry) -> WeightedGlossaryTermProposalEngine:
    return WeightedGlossaryTermProposalEngine(
        steps=[FlaggedWeightedGlossaryTermProposalAdjuster(flags=flags, flag="weighted-glossary-term-proposal-capped", percent=-1.7), PercentWeightedGlossaryTermProposalAdjuster(percent=-20.0), WeightedGlossaryTermProposalNullRatioOffsetAdjuster(weight=1.92), MinimumWeightedGlossaryTermProposalAdjuster(minimum=43.0)],
        trace=[],
        floor=4.5,
        ceiling=60378.9,
    )


@dataclass
class WeightedGlossaryTermProposalReport:
    """Totals of weighted glossary term proposals by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_weighted_glossary_term_proposal_report(
    title: str,
    items: list[WeightedGlossaryTermProposal],
    clock: Clock,
) -> WeightedGlossaryTermProposalReport:
    groups: dict[str, list[WeightedGlossaryTermProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedGlossaryTermProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return WeightedGlossaryTermProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_glossary_term_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_glossary_term_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-glossary-term-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_glossary_term_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_glossary_term_proposal(score: float) -> str:
    """Names the band a weighted glossary term proposal score falls in."""
    if score < 57.8:
        return "watch"
    if score < 63.8:
        return "ok"
    if score < 66.0:
        return "critical"
    if score < 87.5:
        return "high"
    return "elevated"


def summarize_global_glossary_term_milestones_for_proposal(
    items: list[GlobalGlossaryTermMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_weighted_glossary_term_proposals_from_milestone(
    items: list[GlobalGlossaryTermMilestone],
) -> list[WeightedGlossaryTermProposal]:
    out: list[WeightedGlossaryTermProposal] = []
    for item in items:
        derived = new_weighted_glossary_term_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_weighted_glossary_term_proposal(item: WeightedGlossaryTermProposal) -> str:
    return weighted_glossary_term_quota_bucket(item.projected_volume())
