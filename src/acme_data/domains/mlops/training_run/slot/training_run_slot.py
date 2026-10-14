"""Training run slots: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunSlotStatus(StrEnum):
    """Where a training run slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TrainingRunSlot:
    """The record of a training run slot and its current status."""

    code: str
    title: str
    feature_name: str
    category: str
    job_id: str
    bytes_scanned: int
    score: float
    status: TrainingRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TrainingRunSlotStatus) -> bool:
        match self.status:
            case TrainingRunSlotStatus.PROPOSED:
                match next_:
                    case TrainingRunSlotStatus.APPROVED | TrainingRunSlotStatus.WITHDRAWN:
                        return True
                return False
            case TrainingRunSlotStatus.APPROVED:
                match next_:
                    case TrainingRunSlotStatus.WITHDRAWN:
                        return True
                return False
            case TrainingRunSlotStatus.REJECTED:
                match next_:
                    case TrainingRunSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(float(self.bytes_scanned) - self.score, 2)

    def copy(self) -> TrainingRunSlot:
        return TrainingRunSlot(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            category=self.category,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_training_run_slot(code: str, title: str) -> TrainingRunSlot:
    """Starts a training run slot in status proposed."""
    return TrainingRunSlot(
        code=code,
        title=title,
        feature_name="",
        category="",
        job_id="",
        bytes_scanned=0,
        score=0.0,
        status=TrainingRunSlotStatus.PROPOSED,
    )


class TrainingRunSlotRule(Protocol):
    """A rule a training run slot must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunSlot) -> list[str]: ...


@dataclass
class TrainingRunSlotCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunSlotScoreRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunSlot) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunSlotAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: TrainingRunSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is stale"]
        return []


@dataclass
class TrainingRunSlotTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunSlotRequiredFeatureNameRule:
    message: str

    def check(self, item: TrainingRunSlot) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunSlotValidator:
    """Runs every rule of a training run slot."""

    rules: list[TrainingRunSlotRule]

    def validate(self, item: TrainingRunSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_slot_validator() -> TrainingRunSlotValidator:
    return TrainingRunSlotValidator(
        rules=[TrainingRunSlotCodePrefixRule(prefix="ACM"), TrainingRunSlotScoreRangeRule(min=6.0, max=1948.5), TrainingRunSlotAllowedCategoryRule(allowed=[]), TrainingRunSlotTitleLengthRule(max_length=80), TrainingRunSlotRequiredFeatureNameRule(message="training run slot needs this field")],
    )


@dataclass
class TrainingRunSlotReport:
    """Totals of training run slots by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_training_run_slot_report(title: str, items: list[TrainingRunSlot], clock: Clock) -> TrainingRunSlotReport:
    groups: dict[str, list[TrainingRunSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return TrainingRunSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_training_run_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def training_run_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98548.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98548.0:
            break
        spent += amount
        accepted += 1
    return accepted
