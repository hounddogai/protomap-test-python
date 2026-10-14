"""Deployment budgets: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeploymentBudgetStatus(StrEnum):
    """Where a deployment budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeploymentBudget:
    """A deployment budget. Its code is unique within a tenant."""

    code: str
    name: str
    threshold: float
    sequence: int
    owner_id: str
    limit: int
    watermark: int
    attributes: dict[str, str]
    region: str
    status: DeploymentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeploymentBudgetStatus) -> bool:
        match self.status:
            case DeploymentBudgetStatus.IDLE:
                return next_ == DeploymentBudgetStatus.WARMING or next_ == DeploymentBudgetStatus.READY
            case DeploymentBudgetStatus.WARMING:
                return next_ == DeploymentBudgetStatus.DRAINING or next_ == DeploymentBudgetStatus.STOPPED
            case DeploymentBudgetStatus.READY:
                return next_ == DeploymentBudgetStatus.DRAINING or next_ == DeploymentBudgetStatus.STOPPED
            case DeploymentBudgetStatus.DRAINING:
                match next_:
                    case DeploymentBudgetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.watermark) - self.threshold, 2)

    def copy(self) -> DeploymentBudget:
        return DeploymentBudget(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            sequence=self.sequence,
            owner_id=self.owner_id,
            limit=self.limit,
            watermark=self.watermark,
            attributes=self.attributes,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_deployment_budget(code: str, name: str) -> DeploymentBudget:
    """Starts a deployment budget in status idle."""
    return DeploymentBudget(
        code=code,
        name=name,
        threshold=0.0,
        sequence=0,
        owner_id="",
        limit=0,
        watermark=0,
        attributes={},
        region="",
        status=DeploymentBudgetStatus.IDLE,
    )


class DeploymentBudgetRule(Protocol):
    """A rule a deployment budget must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentBudget) -> list[str]: ...


@dataclass
class DeploymentBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeploymentBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class DeploymentBudgetOwnerIdLengthRule:
    max_length: int

    def check(self, item: DeploymentBudget) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentBudgetThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentBudget) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentBudgetRegionLengthRule:
    max_length: int

    def check(self, item: DeploymentBudget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentBudgetValidator:
    """Runs every rule of a deployment budget."""

    rules: list[DeploymentBudgetRule]

    def validate(self, item: DeploymentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_budget_validator() -> DeploymentBudgetValidator:
    return DeploymentBudgetValidator(
        rules=[DeploymentBudgetAllowedCodeRule(allowed=["pending", "seasonal", "seasonal"]), DeploymentBudgetOwnerIdLengthRule(max_length=32), DeploymentBudgetThresholdRangeRule(min=5.6, max=4668.9), DeploymentBudgetRegionLengthRule(max_length=255)],
    )


class DeploymentBudgetAdjuster(Protocol):
    """One step of the deployment budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentBudget, value: float) -> float: ...


@dataclass
class RoundingDeploymentBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDeploymentBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDeploymentBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentBudgetThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: DeploymentBudget, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class DeploymentBudgetEngine:
    """Runs the deployment budget steps in order and keeps a trace of each."""

    steps: list[DeploymentBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentBudget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_budget_engine(flags: Registry) -> DeploymentBudgetEngine:
    return DeploymentBudgetEngine(
        steps=[RoundingDeploymentBudgetAdjuster(step=0.05), PercentDeploymentBudgetAdjuster(percent=-7.8), FlaggedDeploymentBudgetAdjuster(flags=flags, flag="deployment-budget-pending", percent=5.3), DeploymentBudgetThresholdOffsetAdjuster(weight=0.32)],
        trace=[],
        floor=3.8,
        ceiling=91168.0,
    )


@dataclass
class DeploymentBudgetView:
    """How screens and exports show a deployment budget."""

    code_text: str
    name_text: str
    threshold_text: str
    sequence: str
    owner_id: str
    limit_text: str
    watermark: str
    region: str
    status_label: str


def to_deployment_budget_view(item: DeploymentBudget) -> DeploymentBudgetView:
    return DeploymentBudgetView(
        code_text=item.code,
        name_text=item.name,
        threshold_text=format(item.threshold, ".2f"),
        sequence=str(item.sequence),
        owner_id=item.owner_id,
        limit_text=str(item.limit),
        watermark=str(item.watermark),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_budget_views(items: list[DeploymentBudget]) -> list[DeploymentBudgetView]:
    views: list[DeploymentBudgetView] = []
    for item in items:
        views.append(to_deployment_budget_view(item))
    return views


def sum_deployment_budget_view(view: DeploymentBudgetView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_sequence = int(view.sequence)
    parsed_limit = int(view.limit_text)
    return parsed_threshold + float(parsed_sequence) + float(parsed_limit)


@dataclass
class DeploymentBudgetReport:
    """Totals of deployment budgets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_deployment_budget_report(
    title: str,
    items: list[DeploymentBudget],
    clock: Clock,
) -> DeploymentBudgetReport:
    groups: dict[str, list[DeploymentBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return DeploymentBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_deployment_budget_code(code: str) -> str:
    """Puts a deployment budget code in its canonical DB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DB-"):
        return clean
    return f"DB-{clean.replace(' ', '-')}"


def deployment_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_deployment_budget(score: float) -> str:
    """Names the band a deployment budget score falls in."""
    if score < 21.6:
        return "minimal"
    if score < 48.5:
        return "critical"
    if score < 51.9:
        return "watch"
    return "medium"
