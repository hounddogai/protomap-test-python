"""Training run budgets: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.variance.rollback_draft import rollback_draft_weight
from acme_data.domains.mlops.rollback.variance.rollback_rollup import RollbackRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunBudgetStatus(StrEnum):
    """Where a training run budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TrainingRunBudget:
    """One training run budget, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    watermark: int
    schema_version: int
    ceiling: float
    drift: float
    description: str
    status: TrainingRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunBudgetStatus) -> bool:
        match self.status:
            case TrainingRunBudgetStatus.IDLE:
                return next_ == TrainingRunBudgetStatus.READY or next_ == TrainingRunBudgetStatus.DRAINING
            case TrainingRunBudgetStatus.WARMING:
                return next_ == TrainingRunBudgetStatus.DRAINING
            case TrainingRunBudgetStatus.READY:
                return next_ == TrainingRunBudgetStatus.DRAINING or next_ == TrainingRunBudgetStatus.STOPPED
            case TrainingRunBudgetStatus.DRAINING:
                match next_:
                    case TrainingRunBudgetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.schema_version) - float(self.watermark), 2)

    def copy(self) -> TrainingRunBudget:
        return TrainingRunBudget(
            code=self.code,
            label=self.label,
            retries=self.retries,
            watermark=self.watermark,
            schema_version=self.schema_version,
            ceiling=self.ceiling,
            drift=self.drift,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_training_run_budget(code: str, label: str) -> TrainingRunBudget:
    """Starts a training run budget in status idle."""
    return TrainingRunBudget(
        code=code,
        label=label,
        retries=0,
        watermark=0,
        schema_version=0,
        ceiling=0.0,
        drift=0.0,
        description="",
        status=TrainingRunBudgetStatus.IDLE,
    )


class TrainingRunBudgetRule(Protocol):
    """A rule a training run budget must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunBudget) -> list[str]: ...


@dataclass
class TrainingRunBudgetRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunBudgetRetriesRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunBudget) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunBudgetRequiredDescriptionRule:
    message: str

    def check(self, item: TrainingRunBudget) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunBudgetValidator:
    """Runs every rule of a training run budget."""

    rules: list[TrainingRunBudgetRule]

    def validate(self, item: TrainingRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_budget_validator() -> TrainingRunBudgetValidator:
    return TrainingRunBudgetValidator(
        rules=[TrainingRunBudgetRequiredCodeRule(message="training run budget needs this field"), TrainingRunBudgetRetriesRangeRule(min=255, max=86400), TrainingRunBudgetRequiredDescriptionRule(message="training run budget needs this field")],
    )


class TrainingRunBudgetStep(Protocol):
    """One step of the training run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunBudget, value: float) -> float: ...


@dataclass
class FlaggedTrainingRunBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTrainingRunBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelTrainingRunBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TrainingRunBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TrainingRunBudgetEngine:
    """Runs the training run budget steps in order and keeps a trace of each."""

    steps: list[TrainingRunBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunBudget) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_budget_engine(flags: Registry) -> TrainingRunBudgetEngine:
    return TrainingRunBudgetEngine(
        steps=[FlaggedTrainingRunBudgetAdjuster(flags=flags, flag="training-run-budget-pending", percent=3.3), PercentTrainingRunBudgetAdjuster(percent=12.1), LabelTrainingRunBudgetAdjuster(factors={"west": 1.2})],
        trace=[],
        floor=3.8,
        ceiling=20263.9,
    )


@dataclass
class TrainingRunBudgetReport:
    """Totals of training run budgets by label."""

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


def build_training_run_budget_report(
    title: str,
    items: list[TrainingRunBudget],
    clock: Clock,
) -> TrainingRunBudgetReport:
    groups: dict[str, list[TrainingRunBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return TrainingRunBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_training_run_budget(score: float) -> str:
    """Names the band a training run budget score falls in."""
    if score < 63.5:
        return "ok"
    if score < 73.0:
        return "low"
    return "minimal"


def training_run_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_training_run_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rollback_rollups_for_budget(items: list[RollbackRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_training_run_budgets_from_rollup(items: list[RollbackRollup]) -> list[TrainingRunBudget]:
    out: list[TrainingRunBudget] = []
    for item in items:
        derived = new_training_run_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_training_run_budget(item: TrainingRunBudget) -> float:
    return rollback_draft_weight(4, True)
