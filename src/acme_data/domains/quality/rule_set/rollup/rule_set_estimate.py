"""Rule set estimates: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_ledger.lenient_expectation_budget import (
    lenient_expectation_budget_bucket,
)
from acme_data.domains.quality.expectation.expectation_ledger.rolling_expectation_ledger import (
    RollingExpectationLedger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetEstimateStatus(StrEnum):
    """Where a rule set estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetEstimate:
    """The record of a rule set estimate and its current status."""

    code: str
    name: str
    cost: float
    budget: float
    created_at: int
    checksum: str
    status: RuleSetEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetEstimateStatus) -> bool:
        match self.status:
            case RuleSetEstimateStatus.OPEN:
                match next_:
                    case RuleSetEstimateStatus.IN_REVIEW | RuleSetEstimateStatus.ARCHIVED:
                        return True
                return False
            case RuleSetEstimateStatus.IN_REVIEW:
                match next_:
                    case RuleSetEstimateStatus.REOPENED | RuleSetEstimateStatus.ARCHIVED:
                        return True
                return False
            case RuleSetEstimateStatus.RESOLVED:
                return next_ == RuleSetEstimateStatus.REOPENED
            case RuleSetEstimateStatus.REOPENED:
                match next_:
                    case RuleSetEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_load(self) -> float:
        return round(float(self.created_at) + self.budget, 2)

    def copy(self) -> RuleSetEstimate:
        return RuleSetEstimate(
            code=self.code,
            name=self.name,
            cost=self.cost,
            budget=self.budget,
            created_at=self.created_at,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_estimate(code: str, name: str) -> RuleSetEstimate:
    """Starts a rule set estimate in status open."""
    return RuleSetEstimate(
        code=code,
        name=name,
        cost=0.0,
        budget=0.0,
        created_at=0,
        checksum="",
        status=RuleSetEstimateStatus.OPEN,
    )


class RuleSetEstimateRule(Protocol):
    """A rule a rule set estimate must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetEstimate) -> list[str]: ...


@dataclass
class RuleSetEstimateAllowedNameRule:
    allowed: list[str]

    def check(self, item: RuleSetEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class RuleSetEstimateRequiredChecksumRule:
    message: str

    def check(self, item: RuleSetEstimate) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetEstimateChecksumLengthRule:
    max_length: int

    def check(self, item: RuleSetEstimate) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetEstimateCostRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetEstimate) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetEstimateCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetEstimate) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class RuleSetEstimateValidator:
    """Runs every rule of a rule set estimate."""

    rules: list[RuleSetEstimateRule]

    def validate(self, item: RuleSetEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_estimate_validator() -> RuleSetEstimateValidator:
    return RuleSetEstimateValidator(
        rules=[RuleSetEstimateAllowedNameRule(allowed=["strict"]), RuleSetEstimateRequiredChecksumRule(message="rule set estimate needs a value"), RuleSetEstimateChecksumLengthRule(max_length=80), RuleSetEstimateCostRangeRule(min=4.8, max=925.7), RuleSetEstimateCreatedAtRangeRule(min=80, max=1000)],
    )


class RuleSetEstimateFactor(Protocol):
    """One step of the rule set estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetEstimate, value: float) -> float: ...


@dataclass
class RuleSetEstimateCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: RuleSetEstimate, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingRuleSetEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRuleSetEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRuleSetEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRuleSetEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RuleSetEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRuleSetEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RuleSetEstimateEngine:
    """Runs the rule set estimate steps in order and keeps a trace of each."""

    steps: list[RuleSetEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RuleSetEstimate) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rule_set_estimate_engine(flags: Registry) -> RuleSetEstimateEngine:
    return RuleSetEstimateEngine(
        steps=[RuleSetEstimateCreatedAtOffsetAdjuster(weight=0.83), RoundingRuleSetEstimateAdjuster(step=0.25), FlaggedRuleSetEstimateAdjuster(flags=flags, flag="rule-set-estimate-scheduled", percent=-5.5), CapRuleSetEstimateAdjuster(cap=4858.0), NameRuleSetEstimateAdjuster(factors={"online": 1.4, "west": 1.04}), TieredRuleSetEstimateAdjuster(bounds=[6199.0, 9038.0], rates=[0.94, 0.84])],
        trace=[],
        floor=1.5,
        ceiling=44212.7,
    )


@dataclass
class RuleSetEstimateView:
    """How screens and exports show a rule set estimate."""

    code_text: str
    name: str
    cost_text: str
    budget: str
    created_at_text: str
    checksum: str
    status_label: str


def to_rule_set_estimate_view(item: RuleSetEstimate) -> RuleSetEstimateView:
    return RuleSetEstimateView(
        code_text=item.code,
        name=item.name,
        cost_text=format(item.cost, ".2f"),
        budget=format(item.budget, ".2f"),
        created_at_text=str(item.created_at),
        checksum=truncate(item.checksum, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_estimate_views(items: list[RuleSetEstimate]) -> list[RuleSetEstimateView]:
    views: list[RuleSetEstimateView] = []
    for item in items:
        views.append(to_rule_set_estimate_view(item))
    return views


def sum_rule_set_estimate_view(view: RuleSetEstimateView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_budget = float(view.budget)
    parsed_created_at = int(view.created_at_text)
    return parsed_cost + parsed_budget + float(parsed_created_at)


@dataclass
class RuleSetEstimateReport:
    """Totals of rule set estimates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rule_set_estimate_report(title: str, items: list[RuleSetEstimate], clock: Clock) -> RuleSetEstimateReport:
    groups: dict[str, list[RuleSetEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return RuleSetEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rule_set_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rule_set_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_expectation_ledgers_for_estimate(items: list[RollingExpectationLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_rule_set_estimates_from_ledger(items: list[RollingExpectationLedger]) -> list[RuleSetEstimate]:
    out: list[RuleSetEstimate] = []
    for item in items:
        derived = new_rule_set_estimate(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_rule_set_estimate(item: RuleSetEstimate) -> str:
    return lenient_expectation_budget_bucket(item.adjusted_load())
