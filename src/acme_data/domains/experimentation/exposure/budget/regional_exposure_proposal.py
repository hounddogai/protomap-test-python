"""Regional exposure proposals: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.threshold.analysis_cycle import classify_analysis_cycle
from acme_data.domains.experimentation.analysis.threshold.pending_analysis_threshold import PendingAnalysisThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalExposureProposalStatus(StrEnum):
    """Where a regional exposure proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalExposureProposal:
    """A regional exposure proposal as the exposure team keeps it."""

    code: str
    name: str
    limit: int
    partition: str
    retries: int
    attempts: int
    status: RegionalExposureProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExposureProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalExposureProposalStatus) -> bool:
        match self.status:
            case RegionalExposureProposalStatus.IDLE:
                match next_:
                    case RegionalExposureProposalStatus.WARMING:
                        return True
                return False
            case RegionalExposureProposalStatus.WARMING:
                return next_ == RegionalExposureProposalStatus.READY or next_ == RegionalExposureProposalStatus.STOPPED
            case RegionalExposureProposalStatus.READY:
                match next_:
                    case RegionalExposureProposalStatus.DRAINING:
                        return True
                return False
            case RegionalExposureProposalStatus.DRAINING:
                return next_ == RegionalExposureProposalStatus.STOPPED
        return False

    def move_to(self, next_: RegionalExposureProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional exposure proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.retries) + float(self.attempts), 2)

    def copy(self) -> RegionalExposureProposal:
        return RegionalExposureProposal(
            code=self.code,
            name=self.name,
            limit=self.limit,
            partition=self.partition,
            retries=self.retries,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_exposure_proposal(code: str, name: str) -> RegionalExposureProposal:
    """Starts a regional exposure proposal in status idle."""
    return RegionalExposureProposal(
        code=code,
        name=name,
        limit=0,
        partition="",
        retries=0,
        attempts=0,
        status=RegionalExposureProposalStatus.IDLE,
    )


class RegionalExposureProposalRule(Protocol):
    """A rule a regional exposure proposal must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExposureProposal) -> list[str]: ...


@dataclass
class RegionalExposureProposalPartitionLengthRule:
    max_length: int

    def check(self, item: RegionalExposureProposal) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExposureProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExposureProposal) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class RegionalExposureProposalAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExposureProposal) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RegionalExposureProposalValidator:
    """Runs every rule of a regional exposure proposal."""

    rules: list[RegionalExposureProposalRule]

    def validate(self, item: RegionalExposureProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalExposureProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExposureProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_exposure_proposal_validator() -> RegionalExposureProposalValidator:
    return RegionalExposureProposalValidator(
        rules=[RegionalExposureProposalPartitionLengthRule(max_length=32), RegionalExposureProposalRetriesRangeRule(min=255, max=3600), RegionalExposureProposalAttemptsRangeRule(min=3600, max=3600)],
    )


class RegionalExposureProposalFactor(Protocol):
    """One step of the regional exposure proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalExposureProposal, value: float) -> float: ...


@dataclass
class TieredRegionalExposureProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalExposureProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalExposureProposalRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RegionalExposureProposal, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedRegionalExposureProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalExposureProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalExposureProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalExposureProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalExposureProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalExposureProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRegionalExposureProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalExposureProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalExposureProposalEngine:
    """Runs the regional exposure proposal steps in order and keeps a trace of each."""

    steps: list[RegionalExposureProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalExposureProposal) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalExposureProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_exposure_proposal_engine(flags: Registry) -> RegionalExposureProposalEngine:
    return RegionalExposureProposalEngine(
        steps=[TieredRegionalExposureProposalAdjuster(bounds=[2118.0, 2950.0, 3310.0], rates=[0.87, 0.81, 0.99]), RegionalExposureProposalRetriesOffsetAdjuster(weight=1.95), FlaggedRegionalExposureProposalAdjuster(flags=flags, flag="regional-exposure-proposal-pending", percent=2.0), MinimumRegionalExposureProposalAdjuster(minimum=41.6), CapRegionalExposureProposalAdjuster(cap=32974.0), RoundingRegionalExposureProposalAdjuster(step=1.0)],
        trace=[],
        floor=1.8,
        ceiling=91041.1,
    )


@dataclass
class RegionalExposureProposalView:
    """How screens and exports show a regional exposure proposal."""

    code: str
    name_text: str
    limit: str
    partition: str
    retries_text: str
    attempts_text: str
    status_label: str


def to_regional_exposure_proposal_view(item: RegionalExposureProposal) -> RegionalExposureProposalView:
    return RegionalExposureProposalView(
        code=item.code,
        name_text=truncate(item.name, 120),
        limit=str(item.limit),
        partition=truncate(item.partition, 120),
        retries_text=str(item.retries),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_regional_exposure_proposal_views(
    items: list[RegionalExposureProposal],
) -> list[RegionalExposureProposalView]:
    views: list[RegionalExposureProposalView] = []
    for item in items:
        views.append(to_regional_exposure_proposal_view(item))
    return views


def sum_regional_exposure_proposal_view(view: RegionalExposureProposalView) -> float:
    parsed_limit = int(view.limit)
    parsed_retries = int(view.retries_text)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_limit) + float(parsed_retries) + float(parsed_attempts)


@dataclass
class RegionalExposureProposalReport:
    """Totals of regional exposure proposals by name."""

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


def build_regional_exposure_proposal_report(
    title: str,
    items: list[RegionalExposureProposal],
    clock: Clock,
) -> RegionalExposureProposalReport:
    groups: dict[str, list[RegionalExposureProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalExposureProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return RegionalExposureProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_regional_exposure_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-exposure-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_exposure_proposal_code(code: str) -> str:
    """Puts a regional exposure proposal code in its canonical REP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REP-"):
        return clean
    return f"REP-{clean.replace(' ', '-')}"


def classify_regional_exposure_proposal(score: float) -> str:
    """Names the band a regional exposure proposal score falls in."""
    if score < 12.8:
        return "medium"
    if score < 19.8:
        return "elevated"
    return "high"


def summarize_pending_analysis_thresholds_for_proposal(items: list[PendingAnalysisThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_regional_exposure_proposals_from_threshold(
    items: list[PendingAnalysisThreshold],
) -> list[RegionalExposureProposal]:
    out: list[RegionalExposureProposal] = []
    for item in items:
        derived = new_regional_exposure_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_regional_exposure_proposal(item: RegionalExposureProposal) -> str:
    return classify_analysis_cycle(item.effective_exposure())
