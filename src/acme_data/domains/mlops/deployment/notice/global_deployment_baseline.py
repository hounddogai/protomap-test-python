"""Global deployment baselines: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalDeploymentBaselineStatus(StrEnum):
    """Where a global deployment baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalDeploymentBaseline:
    """The record of a global deployment baseline and its current status."""

    code: str
    label: str
    duration_minutes: int
    title: str
    revision: int
    minimum: float
    maximum: float
    row_count: int
    active: bool
    sequence: int
    status: GlobalDeploymentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeploymentBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeploymentBaselineStatus) -> bool:
        match self.status:
            case GlobalDeploymentBaselineStatus.IDLE:
                return next_ == GlobalDeploymentBaselineStatus.DRAINING
            case GlobalDeploymentBaselineStatus.WARMING:
                return next_ == GlobalDeploymentBaselineStatus.DRAINING or next_ == GlobalDeploymentBaselineStatus.STOPPED
            case GlobalDeploymentBaselineStatus.READY:
                return next_ == GlobalDeploymentBaselineStatus.DRAINING
            case GlobalDeploymentBaselineStatus.DRAINING:
                match next_:
                    case GlobalDeploymentBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeploymentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global deployment baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.row_count) + float(self.duration_minutes), 2)

    def copy(self) -> GlobalDeploymentBaseline:
        return GlobalDeploymentBaseline(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            title=self.title,
            revision=self.revision,
            minimum=self.minimum,
            maximum=self.maximum,
            row_count=self.row_count,
            active=self.active,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_deployment_baseline(code: str, label: str) -> GlobalDeploymentBaseline:
    """Starts a global deployment baseline in status idle."""
    return GlobalDeploymentBaseline(
        code=code,
        label=label,
        duration_minutes=0,
        title="",
        revision=0,
        minimum=0.0,
        maximum=0.0,
        row_count=0,
        active=False,
        sequence=0,
        status=GlobalDeploymentBaselineStatus.IDLE,
    )


class GlobalDeploymentBaselineRule(Protocol):
    """A rule a global deployment baseline must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeploymentBaseline) -> list[str]: ...


@dataclass
class GlobalDeploymentBaselineMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalDeploymentBaseline) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class GlobalDeploymentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: GlobalDeploymentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalDeploymentBaselineRequiredCodeRule:
    message: str

    def check(self, item: GlobalDeploymentBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeploymentBaselineLabelLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentBaselineValidator:
    """Runs every rule of a global deployment baseline."""

    rules: list[GlobalDeploymentBaselineRule]

    def validate(self, item: GlobalDeploymentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalDeploymentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeploymentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_deployment_baseline_validator() -> GlobalDeploymentBaselineValidator:
    return GlobalDeploymentBaselineValidator(
        rules=[GlobalDeploymentBaselineMaximumRangeRule(min=1.8, max=742.8), GlobalDeploymentBaselineCodePrefixRule(prefix="REF"), GlobalDeploymentBaselineRequiredCodeRule(message="global deployment baseline needs an entry"), GlobalDeploymentBaselineLabelLengthRule(max_length=64)],
    )


@dataclass
class GlobalDeploymentBaselineReport:
    """Totals of global deployment baselines by label."""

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


def build_global_deployment_baseline_report(
    title: str,
    items: list[GlobalDeploymentBaseline],
    clock: Clock,
) -> GlobalDeploymentBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalDeploymentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_deployment_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_deployment_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
