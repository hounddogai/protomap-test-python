"""Tiered deployment summaries: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredDeploymentSummaryStatus(StrEnum):
    """Where a tiered deployment summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredDeploymentSummary:
    """A tiered deployment summary. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    budget: float
    capacity: int
    discount: float
    status: TieredDeploymentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDeploymentSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredDeploymentSummaryStatus) -> bool:
        match self.status:
            case TieredDeploymentSummaryStatus.NEW:
                match next_:
                    case TieredDeploymentSummaryStatus.RUNNING | TieredDeploymentSummaryStatus.DONE:
                        return True
                return False
            case TieredDeploymentSummaryStatus.QUEUED:
                match next_:
                    case TieredDeploymentSummaryStatus.DONE | TieredDeploymentSummaryStatus.FAILED:
                        return True
                return False
            case TieredDeploymentSummaryStatus.RUNNING:
                match next_:
                    case TieredDeploymentSummaryStatus.DONE | TieredDeploymentSummaryStatus.FAILED:
                        return True
                return False
            case TieredDeploymentSummaryStatus.DONE:
                return next_ == TieredDeploymentSummaryStatus.FAILED
        return False

    def move_to(self, next_: TieredDeploymentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered deployment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered deployment summary'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.budget - float(self.window_days), 2)

    def copy(self) -> TieredDeploymentSummary:
        return TieredDeploymentSummary(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            budget=self.budget,
            capacity=self.capacity,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_deployment_summary(code: str, title: str) -> TieredDeploymentSummary:
    """Starts a tiered deployment summary in status new."""
    return TieredDeploymentSummary(
        code=code,
        title=title,
        window_days=0,
        budget=0.0,
        capacity=0,
        discount=0.0,
        status=TieredDeploymentSummaryStatus.NEW,
    )


class TieredDeploymentSummaryRule(Protocol):
    """A rule a tiered deployment summary must pass. Check returns its problems, or none."""

    def check(self, item: TieredDeploymentSummary) -> list[str]: ...


@dataclass
class TieredDeploymentSummaryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TieredDeploymentSummary) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class TieredDeploymentSummaryCodePrefixRule:
    prefix: str

    def check(self, item: TieredDeploymentSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredDeploymentSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredDeploymentSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class TieredDeploymentSummaryDiscountRangeRule:
    min: float
    max: float

    def check(self, item: TieredDeploymentSummary) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class TieredDeploymentSummaryRequiredTitleRule:
    message: str

    def check(self, item: TieredDeploymentSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDeploymentSummaryValidator:
    """Runs every rule of a tiered deployment summary."""

    rules: list[TieredDeploymentSummaryRule]

    def validate(self, item: TieredDeploymentSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredDeploymentSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDeploymentSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_deployment_summary_validator() -> TieredDeploymentSummaryValidator:
    return TieredDeploymentSummaryValidator(
        rules=[TieredDeploymentSummaryCapacityRangeRule(min=16, max=32), TieredDeploymentSummaryCodePrefixRule(prefix="Q"), TieredDeploymentSummaryAllowedCodeRule(allowed=[]), TieredDeploymentSummaryDiscountRangeRule(min=0.7, max=3276.9), TieredDeploymentSummaryRequiredTitleRule(message="tiered deployment summary needs a value")],
    )


class TieredDeploymentSummaryAdjuster(Protocol):
    """One step of the tiered deployment summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredDeploymentSummary, value: float) -> float: ...


@dataclass
class FlaggedTieredDeploymentSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredDeploymentSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredDeploymentSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredDeploymentSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredDeploymentSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredDeploymentSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredDeploymentSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredDeploymentSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredDeploymentSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredDeploymentSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredDeploymentSummaryEngine:
    """Runs the tiered deployment summary steps in order and keeps a trace of each."""

    steps: list[TieredDeploymentSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredDeploymentSummary) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[TieredDeploymentSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_deployment_summary_engine(flags: Registry) -> TieredDeploymentSummaryEngine:
    return TieredDeploymentSummaryEngine(
        steps=[FlaggedTieredDeploymentSummaryAdjuster(flags=flags, flag="tiered-deployment-summary-batched", percent=-1.0), CapTieredDeploymentSummaryAdjuster(cap=29307.0), RoundingTieredDeploymentSummaryAdjuster(step=0.1), PercentTieredDeploymentSummaryAdjuster(percent=8.3), TieredTieredDeploymentSummaryAdjuster(bounds=[6083.0, 7957.0, 8297.0, 8474.0], rates=[1.05, 1.07, 1.19, 0.84])],
        trace=[],
        floor=0.4,
        ceiling=41813.0,
    )


@dataclass
class TieredDeploymentSummaryReport:
    """Totals of tiered deployment summaries by title."""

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


def build_tiered_deployment_summary_report(
    title: str,
    items: list[TieredDeploymentSummary],
    clock: Clock,
) -> TieredDeploymentSummaryReport:
    groups: dict[str, list[TieredDeploymentSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredDeploymentSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return TieredDeploymentSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_deployment_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9008.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9008.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_deployment_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tiered_deployment_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-deployment-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_tiered_deployment_summary(score: float) -> str:
    """Names the band a tiered deployment summary score falls in."""
    if score < 56.8:
        return "watch"
    if score < 90.1:
        return "ok"
    return "high"
