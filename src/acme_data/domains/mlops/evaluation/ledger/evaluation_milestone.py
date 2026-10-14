"""Evaluation milestones: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationMilestoneStatus(StrEnum):
    """Where a evaluation milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationMilestone:
    """A evaluation milestone as the evaluation team keeps it."""

    code: str
    label: str
    bytes_scanned: int
    owner_team: str
    notes: str
    approved: bool
    minimum: float
    status: EvaluationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationMilestoneStatus) -> bool:
        match self.status:
            case EvaluationMilestoneStatus.NEW:
                return next_ == EvaluationMilestoneStatus.RUNNING or next_ == EvaluationMilestoneStatus.FAILED
            case EvaluationMilestoneStatus.QUEUED:
                match next_:
                    case EvaluationMilestoneStatus.RUNNING | EvaluationMilestoneStatus.DONE:
                        return True
                return False
            case EvaluationMilestoneStatus.RUNNING:
                match next_:
                    case EvaluationMilestoneStatus.DONE:
                        return True
                return False
            case EvaluationMilestoneStatus.DONE:
                return next_ == EvaluationMilestoneStatus.FAILED
        return False

    def move_to(self, next_: EvaluationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'evaluation milestone'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.minimum, 2)

    def copy(self) -> EvaluationMilestone:
        return EvaluationMilestone(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            owner_team=self.owner_team,
            notes=self.notes,
            approved=self.approved,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_evaluation_milestone(code: str, label: str) -> EvaluationMilestone:
    """Starts a evaluation milestone in status new."""
    return EvaluationMilestone(
        code=code,
        label=label,
        bytes_scanned=0,
        owner_team="",
        notes="",
        approved=False,
        minimum=0.0,
        status=EvaluationMilestoneStatus.NEW,
    )


class EvaluationMilestoneRule(Protocol):
    """A rule a evaluation milestone must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationMilestone) -> list[str]: ...


@dataclass
class EvaluationMilestoneBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationMilestone) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class EvaluationMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationMilestoneRequiredCodeRule:
    message: str

    def check(self, item: EvaluationMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationMilestoneNotesLengthRule:
    max_length: int

    def check(self, item: EvaluationMilestone) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationMilestoneValidator:
    """Runs every rule of a evaluation milestone."""

    rules: list[EvaluationMilestoneRule]

    def validate(self, item: EvaluationMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_milestone_validator() -> EvaluationMilestoneValidator:
    return EvaluationMilestoneValidator(
        rules=[EvaluationMilestoneBytesScannedRangeRule(min=16, max=120), EvaluationMilestoneCodePrefixRule(prefix="X"), EvaluationMilestoneRequiredCodeRule(message="evaluation milestone needs this field"), EvaluationMilestoneNotesLengthRule(max_length=3600)],
    )


@dataclass
class EvaluationMilestoneReport:
    """Totals of evaluation milestones by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_evaluation_milestone_report(
    title: str,
    items: list[EvaluationMilestone],
    clock: Clock,
) -> EvaluationMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_evaluation_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def evaluation_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def evaluation_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74772.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74772.0:
            break
        spent += amount
        accepted += 1
    return accepted
