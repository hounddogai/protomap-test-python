"""Strict rollback templates: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictRollbackTemplateStatus(StrEnum):
    """Where a strict rollback template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictRollbackTemplate:
    """A strict rollback template as the rollback team keeps it."""

    code: str
    title: str
    drift: float
    ratio: float
    minimum: float
    revision: int
    schema_version: int
    batch_size: int
    status: StrictRollbackTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRollbackTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictRollbackTemplateStatus) -> bool:
        match self.status:
            case StrictRollbackTemplateStatus.IDLE:
                match next_:
                    case StrictRollbackTemplateStatus.READY | StrictRollbackTemplateStatus.DRAINING:
                        return True
                return False
            case StrictRollbackTemplateStatus.WARMING:
                return next_ == StrictRollbackTemplateStatus.DRAINING or next_ == StrictRollbackTemplateStatus.STOPPED
            case StrictRollbackTemplateStatus.READY:
                match next_:
                    case StrictRollbackTemplateStatus.DRAINING:
                        return True
                return False
            case StrictRollbackTemplateStatus.DRAINING:
                match next_:
                    case StrictRollbackTemplateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictRollbackTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict rollback template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(float(self.revision) + self.drift, 2)

    def copy(self) -> StrictRollbackTemplate:
        return StrictRollbackTemplate(
            code=self.code,
            title=self.title,
            drift=self.drift,
            ratio=self.ratio,
            minimum=self.minimum,
            revision=self.revision,
            schema_version=self.schema_version,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_rollback_template(code: str, title: str) -> StrictRollbackTemplate:
    """Starts a strict rollback template in status idle."""
    return StrictRollbackTemplate(
        code=code,
        title=title,
        drift=0.0,
        ratio=0.0,
        minimum=0.0,
        revision=0,
        schema_version=0,
        batch_size=0,
        status=StrictRollbackTemplateStatus.IDLE,
    )


class StrictRollbackTemplateRule(Protocol):
    """A rule a strict rollback template must pass. Check returns its problems, or none."""

    def check(self, item: StrictRollbackTemplate) -> list[str]: ...


@dataclass
class StrictRollbackTemplateRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictRollbackTemplate) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class StrictRollbackTemplateRequiredCodeRule:
    message: str

    def check(self, item: StrictRollbackTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRollbackTemplateRevisionRangeRule:
    min: int
    max: int

    def check(self, item: StrictRollbackTemplate) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class StrictRollbackTemplateValidator:
    """Runs every rule of a strict rollback template."""

    rules: list[StrictRollbackTemplateRule]

    def validate(self, item: StrictRollbackTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictRollbackTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictRollbackTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_rollback_template_validator() -> StrictRollbackTemplateValidator:
    return StrictRollbackTemplateValidator(
        rules=[StrictRollbackTemplateRatioRangeRule(min=3.3, max=799.4), StrictRollbackTemplateRequiredCodeRule(message="strict rollback template needs an entry"), StrictRollbackTemplateRevisionRangeRule(min=120, max=255)],
    )


@dataclass
class StrictRollbackTemplateReport:
    """Totals of strict rollback templates by title."""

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


def build_strict_rollback_template_report(
    title: str,
    items: list[StrictRollbackTemplate],
    clock: Clock,
) -> StrictRollbackTemplateReport:
    groups: dict[str, list[StrictRollbackTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictRollbackTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return StrictRollbackTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_rollback_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_rollback_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12700.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12700.0:
            break
        spent += amount
        accepted += 1
    return accepted
