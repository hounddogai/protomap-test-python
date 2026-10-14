"""Weighted access request proposals: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedAccessRequestProposalStatus(StrEnum):
    """Where a weighted access request proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedAccessRequestProposal:
    """A weighted access request proposal. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    starts_at: int
    floor_value: float
    column: str
    status: WeightedAccessRequestProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAccessRequestProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedAccessRequestProposalStatus) -> bool:
        match self.status:
            case WeightedAccessRequestProposalStatus.NEW:
                return next_ == WeightedAccessRequestProposalStatus.FAILED
            case WeightedAccessRequestProposalStatus.QUEUED:
                match next_:
                    case WeightedAccessRequestProposalStatus.DONE:
                        return True
                return False
            case WeightedAccessRequestProposalStatus.RUNNING:
                return next_ == WeightedAccessRequestProposalStatus.DONE
            case WeightedAccessRequestProposalStatus.DONE:
                match next_:
                    case WeightedAccessRequestProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedAccessRequestProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted access request proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.floor_value * float(self.starts_at), 2)

    def copy(self) -> WeightedAccessRequestProposal:
        return WeightedAccessRequestProposal(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            starts_at=self.starts_at,
            floor_value=self.floor_value,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_access_request_proposal(code: str, label: str) -> WeightedAccessRequestProposal:
    """Starts a weighted access request proposal in status new."""
    return WeightedAccessRequestProposal(
        code=code,
        label=label,
        owner_id="",
        starts_at=0,
        floor_value=0.0,
        column="",
        status=WeightedAccessRequestProposalStatus.NEW,
    )


class WeightedAccessRequestProposalRule(Protocol):
    """A rule a weighted access request proposal must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAccessRequestProposal) -> list[str]: ...


@dataclass
class WeightedAccessRequestProposalStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedAccessRequestProposal) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class WeightedAccessRequestProposalAllowedLabelRule:
    allowed: list[str]

    def check(self, item: WeightedAccessRequestProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class WeightedAccessRequestProposalRequiredLabelRule:
    message: str

    def check(self, item: WeightedAccessRequestProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAccessRequestProposalCodePrefixRule:
    prefix: str

    def check(self, item: WeightedAccessRequestProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedAccessRequestProposalValidator:
    """Runs every rule of a weighted access request proposal."""

    rules: list[WeightedAccessRequestProposalRule]

    def validate(self, item: WeightedAccessRequestProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedAccessRequestProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAccessRequestProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_access_request_proposal_validator() -> WeightedAccessRequestProposalValidator:
    return WeightedAccessRequestProposalValidator(
        rules=[WeightedAccessRequestProposalStartsAtRangeRule(min=16, max=16), WeightedAccessRequestProposalAllowedLabelRule(allowed=["pending"]), WeightedAccessRequestProposalRequiredLabelRule(message="weighted access request proposal needs an entry"), WeightedAccessRequestProposalCodePrefixRule(prefix="OPS")],
    )


@dataclass
class WeightedAccessRequestProposalView:
    """How screens and exports show a weighted access request proposal."""

    code: str
    label: str
    owner_id: str
    starts_at_text: str
    floor_value: str
    column_text: str
    status_label: str


def to_weighted_access_request_proposal_view(
    item: WeightedAccessRequestProposal,
) -> WeightedAccessRequestProposalView:
    return WeightedAccessRequestProposalView(
        code=item.code,
        label=item.label,
        owner_id=item.owner_id,
        starts_at_text=str(item.starts_at),
        floor_value=format(item.floor_value, ".2f"),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_access_request_proposal_views(
    items: list[WeightedAccessRequestProposal],
) -> list[WeightedAccessRequestProposalView]:
    views: list[WeightedAccessRequestProposalView] = []
    for item in items:
        views.append(to_weighted_access_request_proposal_view(item))
    return views


def sum_weighted_access_request_proposal_view(view: WeightedAccessRequestProposalView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_starts_at) + parsed_floor_value


@dataclass
class WeightedAccessRequestProposalReport:
    """Totals of weighted access request proposals by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_access_request_proposal_report(
    title: str,
    items: list[WeightedAccessRequestProposal],
    clock: Clock,
) -> WeightedAccessRequestProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedAccessRequestProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_access_request_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_access_request_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7770.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7770.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_access_request_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-access-request-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
