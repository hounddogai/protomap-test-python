"""Global join path proposals: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalJoinPathProposalStatus(StrEnum):
    """Where a global join path proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalJoinPathProposal:
    """A global join path proposal as the join path team keeps it."""

    code: str
    label: str
    accuracy: float
    segment: str
    notes: str
    freshness_hours: int
    version: int
    sample_rate: float
    maximum: float
    score: float
    status: GlobalJoinPathProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalJoinPathProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalJoinPathProposalStatus) -> bool:
        match self.status:
            case GlobalJoinPathProposalStatus.PLANNED:
                return next_ == GlobalJoinPathProposalStatus.SCHEDULED
            case GlobalJoinPathProposalStatus.SCHEDULED:
                match next_:
                    case GlobalJoinPathProposalStatus.COMPLETED | GlobalJoinPathProposalStatus.CANCELLED:
                        return True
                return False
            case GlobalJoinPathProposalStatus.IN_PROGRESS:
                return next_ == GlobalJoinPathProposalStatus.COMPLETED or next_ == GlobalJoinPathProposalStatus.CANCELLED
            case GlobalJoinPathProposalStatus.COMPLETED:
                match next_:
                    case GlobalJoinPathProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalJoinPathProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global join path proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(self.maximum + self.sample_rate, 2)

    def copy(self) -> GlobalJoinPathProposal:
        return GlobalJoinPathProposal(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            segment=self.segment,
            notes=self.notes,
            freshness_hours=self.freshness_hours,
            version=self.version,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_join_path_proposal(code: str, label: str) -> GlobalJoinPathProposal:
    """Starts a global join path proposal in status planned."""
    return GlobalJoinPathProposal(
        code=code,
        label=label,
        accuracy=0.0,
        segment="",
        notes="",
        freshness_hours=0,
        version=0,
        sample_rate=0.0,
        maximum=0.0,
        score=0.0,
        status=GlobalJoinPathProposalStatus.PLANNED,
    )


class GlobalJoinPathProposalRule(Protocol):
    """A rule a global join path proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlobalJoinPathProposal) -> list[str]: ...


@dataclass
class GlobalJoinPathProposalAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalJoinPathProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class GlobalJoinPathProposalCodePrefixRule:
    prefix: str

    def check(self, item: GlobalJoinPathProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalJoinPathProposalVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalJoinPathProposal) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalJoinPathProposalRequiredNotesRule:
    message: str

    def check(self, item: GlobalJoinPathProposal) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalJoinPathProposalRequiredCodeRule:
    message: str

    def check(self, item: GlobalJoinPathProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalJoinPathProposalValidator:
    """Runs every rule of a global join path proposal."""

    rules: list[GlobalJoinPathProposalRule]

    def validate(self, item: GlobalJoinPathProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalJoinPathProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalJoinPathProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_join_path_proposal_validator() -> GlobalJoinPathProposalValidator:
    return GlobalJoinPathProposalValidator(
        rules=[GlobalJoinPathProposalAllowedLabelRule(allowed=[]), GlobalJoinPathProposalCodePrefixRule(prefix="X"), GlobalJoinPathProposalVersionRangeRule(min=16, max=16), GlobalJoinPathProposalRequiredNotesRule(message="global join path proposal needs an entry"), GlobalJoinPathProposalRequiredCodeRule(message="global join path proposal needs this field")],
    )


class GlobalJoinPathProposalModifier(Protocol):
    """One step of the global join path proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalJoinPathProposal, value: float) -> float: ...


@dataclass
class MinimumGlobalJoinPathProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalJoinPathProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalJoinPathProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalJoinPathProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalJoinPathProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalJoinPathProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalJoinPathProposalMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: GlobalJoinPathProposal, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class FlaggedGlobalJoinPathProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalJoinPathProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentGlobalJoinPathProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: GlobalJoinPathProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalJoinPathProposalEngine:
    """Runs the global join path proposal steps in order and keeps a trace of each."""

    steps: list[GlobalJoinPathProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalJoinPathProposal) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalJoinPathProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_join_path_proposal_engine(flags: Registry) -> GlobalJoinPathProposalEngine:
    return GlobalJoinPathProposalEngine(
        steps=[MinimumGlobalJoinPathProposalAdjuster(minimum=33.9), PercentGlobalJoinPathProposalAdjuster(percent=0.2), TieredGlobalJoinPathProposalAdjuster(bounds=[6616.0, 7746.0], rates=[0.83, 1.03]), GlobalJoinPathProposalMaximumOffsetAdjuster(weight=1.65), FlaggedGlobalJoinPathProposalAdjuster(flags=flags, flag="global-join-path-proposal-pending", percent=-2.1), SegmentGlobalJoinPathProposalAdjuster(factors={"west": 1.14, "east": 1.31, "online": 0.96})],
        trace=[],
        floor=2.7,
        ceiling=72280.7,
    )


@dataclass
class GlobalJoinPathProposalView:
    """How screens and exports show a global join path proposal."""

    code: str
    label: str
    accuracy: str
    segment: str
    notes_text: str
    freshness_hours: str
    version_text: str
    sample_rate: str
    maximum: str
    score_text: str
    status_label: str


def to_global_join_path_proposal_view(item: GlobalJoinPathProposal) -> GlobalJoinPathProposalView:
    return GlobalJoinPathProposalView(
        code=item.code,
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        segment=item.segment,
        notes_text=item.notes,
        freshness_hours=str(item.freshness_hours),
        version_text=str(item.version),
        sample_rate=format(item.sample_rate, ".2f"),
        maximum=format(item.maximum, ".2f"),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_join_path_proposal_views(items: list[GlobalJoinPathProposal]) -> list[GlobalJoinPathProposalView]:
    views: list[GlobalJoinPathProposalView] = []
    for item in items:
        views.append(to_global_join_path_proposal_view(item))
    return views


def sum_global_join_path_proposal_view(view: GlobalJoinPathProposalView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_version = int(view.version_text)
    return parsed_accuracy + float(parsed_freshness_hours) + float(parsed_version)


def global_join_path_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_join_path_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
