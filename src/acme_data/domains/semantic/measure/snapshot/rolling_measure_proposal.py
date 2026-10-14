"""Rolling measure proposals: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingMeasureProposalStatus(StrEnum):
    """Where a rolling measure proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingMeasureProposal:
    """A rolling measure proposal as the measure team keeps it."""

    code: str
    name: str
    summary: str
    cost: float
    model_id: str
    status: RollingMeasureProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMeasureProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingMeasureProposalStatus) -> bool:
        match self.status:
            case RollingMeasureProposalStatus.REQUESTED:
                match next_:
                    case RollingMeasureProposalStatus.REVOKED:
                        return True
                return False
            case RollingMeasureProposalStatus.GRANTED:
                return next_ == RollingMeasureProposalStatus.REVOKED or next_ == RollingMeasureProposalStatus.EXPIRED
            case RollingMeasureProposalStatus.REVOKED:
                match next_:
                    case RollingMeasureProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMeasureProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling measure proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> RollingMeasureProposal:
        return RollingMeasureProposal(
            code=self.code,
            name=self.name,
            summary=self.summary,
            cost=self.cost,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_measure_proposal(code: str, name: str) -> RollingMeasureProposal:
    """Starts a rolling measure proposal in status requested."""
    return RollingMeasureProposal(
        code=code,
        name=name,
        summary="",
        cost=0.0,
        model_id="",
        status=RollingMeasureProposalStatus.REQUESTED,
    )


class RollingMeasureProposalRule(Protocol):
    """A rule a rolling measure proposal must pass. Check returns its problems, or none."""

    def check(self, item: RollingMeasureProposal) -> list[str]: ...


@dataclass
class RollingMeasureProposalAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: RollingMeasureProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is duplicated"]
        return []


@dataclass
class RollingMeasureProposalCodeLengthRule:
    max_length: int

    def check(self, item: RollingMeasureProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureProposalModelIdLengthRule:
    max_length: int

    def check(self, item: RollingMeasureProposal) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureProposalValidator:
    """Runs every rule of a rolling measure proposal."""

    rules: list[RollingMeasureProposalRule]

    def validate(self, item: RollingMeasureProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingMeasureProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMeasureProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_measure_proposal_validator() -> RollingMeasureProposalValidator:
    return RollingMeasureProposalValidator(
        rules=[RollingMeasureProposalAllowedModelIdRule(allowed=["rolling", "regional"]), RollingMeasureProposalCodeLengthRule(max_length=3600), RollingMeasureProposalModelIdLengthRule(max_length=16)],
    )


class RollingMeasureProposalStep(Protocol):
    """One step of the rolling measure proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMeasureProposal, value: float) -> float: ...


@dataclass
class CapRollingMeasureProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingMeasureProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingMeasureProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingMeasureProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingMeasureProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingMeasureProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameRollingMeasureProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingMeasureProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingMeasureProposalCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: RollingMeasureProposal, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class MinimumRollingMeasureProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingMeasureProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingMeasureProposalEngine:
    """Runs the rolling measure proposal steps in order and keeps a trace of each."""

    steps: list[RollingMeasureProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingMeasureProposal) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingMeasureProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_measure_proposal_engine(flags: Registry) -> RollingMeasureProposalEngine:
    return RollingMeasureProposalEngine(
        steps=[CapRollingMeasureProposalAdjuster(cap=20425.0), FlaggedRollingMeasureProposalAdjuster(flags=flags, flag="rolling-measure-proposal-weighted", percent=5.0), RoundingRollingMeasureProposalAdjuster(step=0.5), NameRollingMeasureProposalAdjuster(factors={"retail": 0.92}), RollingMeasureProposalCostOffsetAdjuster(weight=0.4), MinimumRollingMeasureProposalAdjuster(minimum=3.3)],
        trace=[],
        floor=0.7,
        ceiling=34459.1,
    )


@dataclass
class RollingMeasureProposalView:
    """How screens and exports show a rolling measure proposal."""

    code: str
    name: str
    summary_text: str
    cost: str
    model_id_text: str
    status_label: str


def to_rolling_measure_proposal_view(item: RollingMeasureProposal) -> RollingMeasureProposalView:
    return RollingMeasureProposalView(
        code=item.code,
        name=truncate(item.name, 40),
        summary_text=item.summary,
        cost=format(item.cost, ".2f"),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_measure_proposal_views(items: list[RollingMeasureProposal]) -> list[RollingMeasureProposalView]:
    views: list[RollingMeasureProposalView] = []
    for item in items:
        views.append(to_rolling_measure_proposal_view(item))
    return views


def sum_rolling_measure_proposal_view(view: RollingMeasureProposalView) -> float:
    parsed_cost = float(view.cost)
    return parsed_cost


@dataclass
class RollingMeasureProposalReport:
    """Totals of rolling measure proposals by name."""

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


def build_rolling_measure_proposal_report(
    title: str,
    items: list[RollingMeasureProposal],
    clock: Clock,
) -> RollingMeasureProposalReport:
    groups: dict[str, list[RollingMeasureProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingMeasureProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RollingMeasureProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_measure_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rolling_measure_proposal(score: float) -> str:
    """Names the band a rolling measure proposal score falls in."""
    if score < 3.1:
        return "medium"
    if score < 44.2:
        return "high"
    if score < 98.5:
        return "watch"
    return "minimal"
