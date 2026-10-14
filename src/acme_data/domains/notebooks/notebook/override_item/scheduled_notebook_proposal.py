"""Scheduled notebook proposals: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_target.fallback_parameter_rule import (
    FallbackParameterRule,
    classify_fallback_parameter_rule,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledNotebookProposalStatus(StrEnum):
    """Where a scheduled notebook proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledNotebookProposal:
    """A scheduled notebook proposal. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    region: str
    freshness_hours: int
    budget: float
    created_at: int
    status: ScheduledNotebookProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledNotebookProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledNotebookProposalStatus) -> bool:
        match self.status:
            case ScheduledNotebookProposalStatus.PLANNED:
                return next_ == ScheduledNotebookProposalStatus.SCHEDULED or next_ == ScheduledNotebookProposalStatus.CANCELLED
            case ScheduledNotebookProposalStatus.SCHEDULED:
                return next_ == ScheduledNotebookProposalStatus.IN_PROGRESS or next_ == ScheduledNotebookProposalStatus.COMPLETED
            case ScheduledNotebookProposalStatus.IN_PROGRESS:
                return next_ == ScheduledNotebookProposalStatus.CANCELLED
            case ScheduledNotebookProposalStatus.COMPLETED:
                match next_:
                    case ScheduledNotebookProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledNotebookProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled notebook proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled notebook proposal'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.freshness_hours) - float(self.created_at), 2)

    def copy(self) -> ScheduledNotebookProposal:
        return ScheduledNotebookProposal(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            region=self.region,
            freshness_hours=self.freshness_hours,
            budget=self.budget,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_notebook_proposal(code: str, name: str) -> ScheduledNotebookProposal:
    """Starts a scheduled notebook proposal in status planned."""
    return ScheduledNotebookProposal(
        code=code,
        name=name,
        owner_team="",
        region="",
        freshness_hours=0,
        budget=0.0,
        created_at=0,
        status=ScheduledNotebookProposalStatus.PLANNED,
    )


class ScheduledNotebookProposalRule(Protocol):
    """A rule a scheduled notebook proposal must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledNotebookProposal) -> list[str]: ...


@dataclass
class ScheduledNotebookProposalCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledNotebookProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledNotebookProposalRequiredCodeRule:
    message: str

    def check(self, item: ScheduledNotebookProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledNotebookProposalCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledNotebookProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledNotebookProposalValidator:
    """Runs every rule of a scheduled notebook proposal."""

    rules: list[ScheduledNotebookProposalRule]

    def validate(self, item: ScheduledNotebookProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledNotebookProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledNotebookProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_notebook_proposal_validator() -> ScheduledNotebookProposalValidator:
    return ScheduledNotebookProposalValidator(
        rules=[ScheduledNotebookProposalCodeLengthRule(max_length=86400), ScheduledNotebookProposalRequiredCodeRule(message="scheduled notebook proposal needs this field"), ScheduledNotebookProposalCodePrefixRule(prefix="Q")],
    )


@dataclass
class ScheduledNotebookProposalView:
    """How screens and exports show a scheduled notebook proposal."""

    code_text: str
    name: str
    owner_team_text: str
    region_text: str
    freshness_hours: str
    budget: str
    created_at: str
    status_label: str


def to_scheduled_notebook_proposal_view(item: ScheduledNotebookProposal) -> ScheduledNotebookProposalView:
    return ScheduledNotebookProposalView(
        code_text=truncate(item.code, 120),
        name=item.name,
        owner_team_text=item.owner_team,
        region_text=truncate(item.region, 80),
        freshness_hours=str(item.freshness_hours),
        budget=format(item.budget, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_notebook_proposal_views(
    items: list[ScheduledNotebookProposal],
) -> list[ScheduledNotebookProposalView]:
    views: list[ScheduledNotebookProposalView] = []
    for item in items:
        views.append(to_scheduled_notebook_proposal_view(item))
    return views


def sum_scheduled_notebook_proposal_view(view: ScheduledNotebookProposalView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_budget = float(view.budget)
    parsed_created_at = int(view.created_at)
    return float(parsed_freshness_hours) + parsed_budget + float(parsed_created_at)


def normalize_scheduled_notebook_proposal_code(code: str) -> str:
    """Puts a scheduled notebook proposal code in its canonical SNP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SNP-"):
        return clean
    return f"SNP-{clean.replace(' ', '-')}"


def scheduled_notebook_proposal_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def scheduled_notebook_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_fallback_parameter_rules_for_proposal(items: list[FallbackParameterRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_scheduled_notebook_proposals_from_rule(
    items: list[FallbackParameterRule],
) -> list[ScheduledNotebookProposal]:
    out: list[ScheduledNotebookProposal] = []
    for item in items:
        derived = new_scheduled_notebook_proposal(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_scheduled_notebook_proposal(item: ScheduledNotebookProposal) -> str:
    return classify_fallback_parameter_rule(item.net_volume())
