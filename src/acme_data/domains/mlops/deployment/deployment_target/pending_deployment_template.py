"""Pending deployment templates: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingDeploymentTemplateStatus(StrEnum):
    """Where a pending deployment template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingDeploymentTemplate:
    """One pending deployment template, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    updated_at: int
    description: str
    label: str
    batch_size: int
    capacity: int
    schema_version: int
    status: PendingDeploymentTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeploymentTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingDeploymentTemplateStatus) -> bool:
        match self.status:
            case PendingDeploymentTemplateStatus.OPEN:
                match next_:
                    case PendingDeploymentTemplateStatus.IN_REVIEW:
                        return True
                return False
            case PendingDeploymentTemplateStatus.IN_REVIEW:
                match next_:
                    case PendingDeploymentTemplateStatus.REOPENED | PendingDeploymentTemplateStatus.ARCHIVED:
                        return True
                return False
            case PendingDeploymentTemplateStatus.RESOLVED:
                match next_:
                    case PendingDeploymentTemplateStatus.REOPENED | PendingDeploymentTemplateStatus.ARCHIVED:
                        return True
                return False
            case PendingDeploymentTemplateStatus.REOPENED:
                return next_ == PendingDeploymentTemplateStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingDeploymentTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending deployment template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.capacity) + float(self.schema_version), 2)

    def copy(self) -> PendingDeploymentTemplate:
        return PendingDeploymentTemplate(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            updated_at=self.updated_at,
            description=self.description,
            label=self.label,
            batch_size=self.batch_size,
            capacity=self.capacity,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_deployment_template(code: str, title: str) -> PendingDeploymentTemplate:
    """Starts a pending deployment template in status open."""
    return PendingDeploymentTemplate(
        code=code,
        title=title,
        reviewer="",
        updated_at=0,
        description="",
        label="",
        batch_size=0,
        capacity=0,
        schema_version=0,
        status=PendingDeploymentTemplateStatus.OPEN,
    )


class PendingDeploymentTemplateRule(Protocol):
    """A rule a pending deployment template must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeploymentTemplate) -> list[str]: ...


@dataclass
class PendingDeploymentTemplateReviewerLengthRule:
    max_length: int

    def check(self, item: PendingDeploymentTemplate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeploymentTemplateCapacityRangeRule:
    min: int
    max: int

    def check(self, item: PendingDeploymentTemplate) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class PendingDeploymentTemplateRequiredReviewerRule:
    message: str

    def check(self, item: PendingDeploymentTemplate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentTemplateRequiredDescriptionRule:
    message: str

    def check(self, item: PendingDeploymentTemplate) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentTemplateRequiredTitleRule:
    message: str

    def check(self, item: PendingDeploymentTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentTemplateValidator:
    """Runs every rule of a pending deployment template."""

    rules: list[PendingDeploymentTemplateRule]

    def validate(self, item: PendingDeploymentTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDeploymentTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeploymentTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_deployment_template_validator() -> PendingDeploymentTemplateValidator:
    return PendingDeploymentTemplateValidator(
        rules=[PendingDeploymentTemplateReviewerLengthRule(max_length=80), PendingDeploymentTemplateCapacityRangeRule(min=32, max=255), PendingDeploymentTemplateRequiredReviewerRule(message="pending deployment template needs a value"), PendingDeploymentTemplateRequiredDescriptionRule(message="pending deployment template needs an entry"), PendingDeploymentTemplateRequiredTitleRule(message="pending deployment template needs an entry")],
    )


class PendingDeploymentTemplateStep(Protocol):
    """One step of the pending deployment template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDeploymentTemplate, value: float) -> float: ...


@dataclass
class RoundingPendingDeploymentTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingDeploymentTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitlePendingDeploymentTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingDeploymentTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingDeploymentTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingDeploymentTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingDeploymentTemplateEngine:
    """Runs the pending deployment template steps in order and keeps a trace of each."""

    steps: list[PendingDeploymentTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingDeploymentTemplate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingDeploymentTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_deployment_template_engine(flags: Registry) -> PendingDeploymentTemplateEngine:
    return PendingDeploymentTemplateEngine(
        steps=[RoundingPendingDeploymentTemplateAdjuster(step=5.0), TitlePendingDeploymentTemplateAdjuster(factors={"north": 0.91, "online": 1.35, "east": 0.77}), FlaggedPendingDeploymentTemplateAdjuster(flags=flags, flag="pending-deployment-template-fallback", percent=-8.9)],
        trace=[],
        floor=0.2,
        ceiling=41626.0,
    )


@dataclass
class PendingDeploymentTemplateReport:
    """Totals of pending deployment templates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_pending_deployment_template_report(
    title: str,
    items: list[PendingDeploymentTemplate],
    clock: Clock,
) -> PendingDeploymentTemplateReport:
    groups: dict[str, list[PendingDeploymentTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingDeploymentTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return PendingDeploymentTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_deployment_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90523.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90523.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_deployment_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
