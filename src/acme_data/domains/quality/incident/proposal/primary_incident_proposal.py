"""Primary incident proposals: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_estimate.capped_incident_milestone import CappedIncidentMilestone
from acme_data.domains.quality.incident.incident_estimate.manual_incident_forecast import (
    manual_incident_forecast_bucket,
)
from acme_data.kit.text import normalize


class PrimaryIncidentProposalStatus(StrEnum):
    """Where a primary incident proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryIncidentProposal:
    """The record of a primary incident proposal and its current status."""

    code: str
    label: str
    cost: float
    budget: float
    capacity: int
    status: PrimaryIncidentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIncidentProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIncidentProposalStatus) -> bool:
        match self.status:
            case PrimaryIncidentProposalStatus.CREATED:
                return next_ == PrimaryIncidentProposalStatus.VALIDATED or next_ == PrimaryIncidentProposalStatus.RETIRED
            case PrimaryIncidentProposalStatus.VALIDATED:
                match next_:
                    case PrimaryIncidentProposalStatus.RETIRED:
                        return True
                return False
            case PrimaryIncidentProposalStatus.PUBLISHED:
                match next_:
                    case PrimaryIncidentProposalStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryIncidentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary incident proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(self.cost * self.budget, 2)

    def copy(self) -> PrimaryIncidentProposal:
        return PrimaryIncidentProposal(
            code=self.code,
            label=self.label,
            cost=self.cost,
            budget=self.budget,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_incident_proposal(code: str, label: str) -> PrimaryIncidentProposal:
    """Starts a primary incident proposal in status created."""
    return PrimaryIncidentProposal(
        code=code,
        label=label,
        cost=0.0,
        budget=0.0,
        capacity=0,
        status=PrimaryIncidentProposalStatus.CREATED,
    )


class PrimaryIncidentProposalRule(Protocol):
    """A rule a primary incident proposal must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIncidentProposal) -> list[str]: ...


@dataclass
class PrimaryIncidentProposalLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryIncidentProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIncidentProposalRequiredLabelRule:
    message: str

    def check(self, item: PrimaryIncidentProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryIncidentProposalCostRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryIncidentProposal) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PrimaryIncidentProposalValidator:
    """Runs every rule of a primary incident proposal."""

    rules: list[PrimaryIncidentProposalRule]

    def validate(self, item: PrimaryIncidentProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryIncidentProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIncidentProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_incident_proposal_validator() -> PrimaryIncidentProposalValidator:
    return PrimaryIncidentProposalValidator(
        rules=[PrimaryIncidentProposalLabelLengthRule(max_length=1000), PrimaryIncidentProposalRequiredLabelRule(message="primary incident proposal needs a value"), PrimaryIncidentProposalCostRangeRule(min=1.1, max=1199.3)],
    )


@dataclass
class PrimaryIncidentProposalView:
    """How screens and exports show a primary incident proposal."""

    code: str
    label: str
    cost_text: str
    budget_text: str
    capacity_text: str
    status_label: str


def to_primary_incident_proposal_view(item: PrimaryIncidentProposal) -> PrimaryIncidentProposalView:
    return PrimaryIncidentProposalView(
        code=item.code,
        label=item.label,
        cost_text=format(item.cost, ".2f"),
        budget_text=format(item.budget, ".2f"),
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_primary_incident_proposal_views(items: list[PrimaryIncidentProposal]) -> list[PrimaryIncidentProposalView]:
    views: list[PrimaryIncidentProposalView] = []
    for item in items:
        views.append(to_primary_incident_proposal_view(item))
    return views


def sum_primary_incident_proposal_view(view: PrimaryIncidentProposalView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_budget = float(view.budget_text)
    parsed_capacity = int(view.capacity_text)
    return parsed_cost + parsed_budget + float(parsed_capacity)


def normalize_primary_incident_proposal_code(code: str) -> str:
    """Puts a primary incident proposal code in its canonical PIP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PIP-"):
        return clean
    return f"PIP-{clean.replace(' ', '-')}"


def classify_primary_incident_proposal(score: float) -> str:
    """Names the band a primary incident proposal score falls in."""
    if score < 43.0:
        return "minimal"
    if score < 84.0:
        return "critical"
    if score < 87.9:
        return "elevated"
    return "low"


def primary_incident_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_capped_incident_milestones_for_proposal(items: list[CappedIncidentMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_incident_proposals_from_milestone(
    items: list[CappedIncidentMilestone],
) -> list[PrimaryIncidentProposal]:
    out: list[PrimaryIncidentProposal] = []
    for item in items:
        derived = new_primary_incident_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_primary_incident_proposal(item: PrimaryIncidentProposal) -> str:
    return manual_incident_forecast_bucket(item.projected_exposure())
