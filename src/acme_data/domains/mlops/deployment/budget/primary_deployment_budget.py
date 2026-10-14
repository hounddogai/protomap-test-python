"""Primary deployment budgets: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDeploymentBudgetStatus(StrEnum):
    """Where a primary deployment budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryDeploymentBudget:
    """The record of a primary deployment budget and its current status."""

    code: str
    name: str
    retries: int
    segment: str
    phone: str
    archived: bool
    source: str
    capacity: int
    status: PrimaryDeploymentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDeploymentBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDeploymentBudgetStatus) -> bool:
        match self.status:
            case PrimaryDeploymentBudgetStatus.IDLE:
                match next_:
                    case PrimaryDeploymentBudgetStatus.WARMING:
                        return True
                return False
            case PrimaryDeploymentBudgetStatus.WARMING:
                match next_:
                    case PrimaryDeploymentBudgetStatus.STOPPED:
                        return True
                return False
            case PrimaryDeploymentBudgetStatus.READY:
                match next_:
                    case PrimaryDeploymentBudgetStatus.STOPPED:
                        return True
                return False
            case PrimaryDeploymentBudgetStatus.DRAINING:
                return next_ == PrimaryDeploymentBudgetStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryDeploymentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary deployment budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary deployment budget'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.retries) - float(self.capacity), 2)

    def copy(self) -> PrimaryDeploymentBudget:
        return PrimaryDeploymentBudget(
            code=self.code,
            name=self.name,
            retries=self.retries,
            segment=self.segment,
            phone=self.phone,
            archived=self.archived,
            source=self.source,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_deployment_budget(code: str, name: str) -> PrimaryDeploymentBudget:
    """Starts a primary deployment budget in status idle."""
    return PrimaryDeploymentBudget(
        code=code,
        name=name,
        retries=0,
        segment="",
        phone="",
        archived=False,
        source="",
        capacity=0,
        status=PrimaryDeploymentBudgetStatus.IDLE,
    )


class PrimaryDeploymentBudgetRule(Protocol):
    """A rule a primary deployment budget must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDeploymentBudget) -> list[str]: ...


@dataclass
class PrimaryDeploymentBudgetCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryDeploymentBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryDeploymentBudgetRequiredSegmentRule:
    message: str

    def check(self, item: PrimaryDeploymentBudget) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDeploymentBudgetCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryDeploymentBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDeploymentBudgetSegmentLengthRule:
    max_length: int

    def check(self, item: PrimaryDeploymentBudget) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDeploymentBudgetValidator:
    """Runs every rule of a primary deployment budget."""

    rules: list[PrimaryDeploymentBudgetRule]

    def validate(self, item: PrimaryDeploymentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryDeploymentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDeploymentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_deployment_budget_validator() -> PrimaryDeploymentBudgetValidator:
    return PrimaryDeploymentBudgetValidator(
        rules=[PrimaryDeploymentBudgetCodePrefixRule(prefix="ACM"), PrimaryDeploymentBudgetRequiredSegmentRule(message="primary deployment budget needs this field"), PrimaryDeploymentBudgetCodeLengthRule(max_length=64), PrimaryDeploymentBudgetSegmentLengthRule(max_length=32)],
    )


class PrimaryDeploymentBudgetFactor(Protocol):
    """One step of the primary deployment budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDeploymentBudget, value: float) -> float: ...


@dataclass
class PercentPrimaryDeploymentBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryDeploymentBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryDeploymentBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryDeploymentBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryDeploymentBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryDeploymentBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryDeploymentBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryDeploymentBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentPrimaryDeploymentBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PrimaryDeploymentBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryDeploymentBudgetEngine:
    """Runs the primary deployment budget steps in order and keeps a trace of each."""

    steps: list[PrimaryDeploymentBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryDeploymentBudget) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[PrimaryDeploymentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_deployment_budget_engine(flags: Registry) -> PrimaryDeploymentBudgetEngine:
    return PrimaryDeploymentBudgetEngine(
        steps=[PercentPrimaryDeploymentBudgetAdjuster(percent=-20.5), CapPrimaryDeploymentBudgetAdjuster(cap=13315.0), FlaggedPrimaryDeploymentBudgetAdjuster(flags=flags, flag="primary-deployment-budget-adaptive", percent=3.8), TieredPrimaryDeploymentBudgetAdjuster(bounds=[3767.0, 5489.0, 8010.0, 8570.0], rates=[1.12, 0.98, 1.17, 0.9]), SegmentPrimaryDeploymentBudgetAdjuster(factors={"online": 1.02, "south": 1.26, "north": 1.4})],
        trace=[],
        floor=2.6,
        ceiling=60145.1,
    )


@dataclass
class PrimaryDeploymentBudgetView:
    """How screens and exports show a primary deployment budget."""

    code: str
    name: str
    retries: str
    segment_text: str
    phone_text: str
    archived: str
    source: str
    capacity: str
    status_label: str


def to_primary_deployment_budget_view(item: PrimaryDeploymentBudget) -> PrimaryDeploymentBudgetView:
    return PrimaryDeploymentBudgetView(
        code=item.code,
        name=item.name,
        retries=str(item.retries),
        segment_text=item.segment,
        phone_text=truncate(item.phone, 40),
        archived=f"{item.archived}",
        source=item.source,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_primary_deployment_budget_views(items: list[PrimaryDeploymentBudget]) -> list[PrimaryDeploymentBudgetView]:
    views: list[PrimaryDeploymentBudgetView] = []
    for item in items:
        views.append(to_primary_deployment_budget_view(item))
    return views


def sum_primary_deployment_budget_view(view: PrimaryDeploymentBudgetView) -> float:
    parsed_retries = int(view.retries)
    parsed_capacity = int(view.capacity)
    return float(parsed_retries) + float(parsed_capacity)


@dataclass
class PrimaryDeploymentBudgetReport:
    """Totals of primary deployment budgets by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_deployment_budget_report(
    title: str,
    items: list[PrimaryDeploymentBudget],
    clock: Clock,
) -> PrimaryDeploymentBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryDeploymentBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_deployment_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_primary_deployment_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
