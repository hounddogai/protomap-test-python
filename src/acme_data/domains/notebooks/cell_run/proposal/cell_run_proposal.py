"""Cell run proposals: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_review.default_parameter_agreement import (
    DefaultParameterAgreement,
)
from acme_data.domains.notebooks.parameter.parameter_review.parameter_window import parameter_window_weight
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunProposalStatus(StrEnum):
    """Where a cell run proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunProposal:
    """The record of a cell run proposal and its current status."""

    code: str
    name: str
    owner_id: str
    minimum: float
    unit: str
    drift: float
    expires_at: int
    status: CellRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunProposalStatus) -> bool:
        match self.status:
            case CellRunProposalStatus.OPEN:
                return next_ == CellRunProposalStatus.REOPENED
            case CellRunProposalStatus.IN_REVIEW:
                match next_:
                    case CellRunProposalStatus.REOPENED | CellRunProposalStatus.ARCHIVED:
                        return True
                return False
            case CellRunProposalStatus.RESOLVED:
                return next_ == CellRunProposalStatus.REOPENED or next_ == CellRunProposalStatus.ARCHIVED
            case CellRunProposalStatus.REOPENED:
                match next_:
                    case CellRunProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(self.minimum - float(self.expires_at), 2)

    def copy(self) -> CellRunProposal:
        return CellRunProposal(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            minimum=self.minimum,
            unit=self.unit,
            drift=self.drift,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_cell_run_proposal(code: str, name: str) -> CellRunProposal:
    """Starts a cell run proposal in status open."""
    return CellRunProposal(
        code=code,
        name=name,
        owner_id="",
        minimum=0.0,
        unit="",
        drift=0.0,
        expires_at=0,
        status=CellRunProposalStatus.OPEN,
    )


class CellRunProposalRule(Protocol):
    """A rule a cell run proposal must pass. Check returns its problems, or none."""

    def check(self, item: CellRunProposal) -> list[str]: ...


@dataclass
class CellRunProposalOwnerIdLengthRule:
    max_length: int

    def check(self, item: CellRunProposal) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunProposalNameLengthRule:
    max_length: int

    def check(self, item: CellRunProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunProposalDriftRangeRule:
    min: float
    max: float

    def check(self, item: CellRunProposal) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class CellRunProposalValidator:
    """Runs every rule of a cell run proposal."""

    rules: list[CellRunProposalRule]

    def validate(self, item: CellRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_proposal_validator() -> CellRunProposalValidator:
    return CellRunProposalValidator(
        rules=[CellRunProposalOwnerIdLengthRule(max_length=120), CellRunProposalNameLengthRule(max_length=80), CellRunProposalDriftRangeRule(min=8.4, max=1254.6)],
    )


class CellRunProposalAdjuster(Protocol):
    """One step of the cell run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunProposal, value: float) -> float: ...


@dataclass
class FlaggedCellRunProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCellRunProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCellRunProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CellRunProposalMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: CellRunProposal, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class RoundingCellRunProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CellRunProposalEngine:
    """Runs the cell run proposal steps in order and keeps a trace of each."""

    steps: list[CellRunProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CellRunProposal) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cell_run_proposal_engine(flags: Registry) -> CellRunProposalEngine:
    return CellRunProposalEngine(
        steps=[FlaggedCellRunProposalAdjuster(flags=flags, flag="cell-run-proposal-legacy", percent=-7.0), PercentCellRunProposalAdjuster(percent=-18.3), CapCellRunProposalAdjuster(cap=10159.0), CellRunProposalMinimumOffsetAdjuster(weight=1.26), RoundingCellRunProposalAdjuster(step=0.1)],
        trace=[],
        floor=1.3,
        ceiling=84358.3,
    )


@dataclass
class CellRunProposalView:
    """How screens and exports show a cell run proposal."""

    code_text: str
    name: str
    owner_id: str
    minimum: str
    unit: str
    drift: str
    expires_at: str
    status_label: str


def to_cell_run_proposal_view(item: CellRunProposal) -> CellRunProposalView:
    return CellRunProposalView(
        code_text=item.code,
        name=item.name,
        owner_id=truncate(item.owner_id, 40),
        minimum=format(item.minimum, ".2f"),
        unit=item.unit,
        drift=format(item.drift, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_proposal_views(items: list[CellRunProposal]) -> list[CellRunProposalView]:
    views: list[CellRunProposalView] = []
    for item in items:
        views.append(to_cell_run_proposal_view(item))
    return views


def sum_cell_run_proposal_view(view: CellRunProposalView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_drift = float(view.drift)
    parsed_expires_at = int(view.expires_at)
    return parsed_minimum + parsed_drift + float(parsed_expires_at)


def merge_cell_run_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_cell_run_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_parameter_agreements_for_proposal(items: list[DefaultParameterAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_cell_run_proposals_from_agreement(items: list[DefaultParameterAgreement]) -> list[CellRunProposal]:
    out: list[CellRunProposal] = []
    for item in items:
        derived = new_cell_run_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_cell_run_proposal(item: CellRunProposal) -> float:
    return parameter_window_weight(9, True)
