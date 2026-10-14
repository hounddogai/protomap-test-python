"""Scheduled analysis rules: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.variance.default_exposure_agreement import (
    DefaultExposureAgreement,
    default_exposure_agreement_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledAnalysisRuleStatus(StrEnum):
    """Where a scheduled analysis rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledAnalysisRule:
    """One scheduled analysis rule, with what the planners need to act on it."""

    code: str
    name: str
    watermark: int
    drift: float
    cost: float
    bytes_scanned: int
    status: ScheduledAnalysisRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAnalysisRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAnalysisRuleStatus) -> bool:
        match self.status:
            case ScheduledAnalysisRuleStatus.REQUESTED:
                return next_ == ScheduledAnalysisRuleStatus.REVOKED
            case ScheduledAnalysisRuleStatus.GRANTED:
                match next_:
                    case ScheduledAnalysisRuleStatus.REVOKED:
                        return True
                return False
            case ScheduledAnalysisRuleStatus.REVOKED:
                return next_ == ScheduledAnalysisRuleStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledAnalysisRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled analysis rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_value(self) -> float:
        return round(self.cost + self.drift, 2)

    def copy(self) -> ScheduledAnalysisRule:
        return ScheduledAnalysisRule(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            drift=self.drift,
            cost=self.cost,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_analysis_rule(code: str, name: str) -> ScheduledAnalysisRule:
    """Starts a scheduled analysis rule in status requested."""
    return ScheduledAnalysisRule(
        code=code,
        name=name,
        watermark=0,
        drift=0.0,
        cost=0.0,
        bytes_scanned=0,
        status=ScheduledAnalysisRuleStatus.REQUESTED,
    )


class ScheduledAnalysisRuleRule(Protocol):
    """A rule a scheduled analysis rule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAnalysisRule) -> list[str]: ...


@dataclass
class ScheduledAnalysisRuleCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisRuleCostRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledAnalysisRule) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ScheduledAnalysisRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledAnalysisRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ScheduledAnalysisRuleValidator:
    """Runs every rule of a scheduled analysis rule."""

    rules: list[ScheduledAnalysisRuleRule]

    def validate(self, item: ScheduledAnalysisRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledAnalysisRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAnalysisRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_analysis_rule_validator() -> ScheduledAnalysisRuleValidator:
    return ScheduledAnalysisRuleValidator(
        rules=[ScheduledAnalysisRuleCodeLengthRule(max_length=16), ScheduledAnalysisRuleCostRangeRule(min=5.0, max=2438.4), ScheduledAnalysisRuleAllowedCodeRule(allowed=["adaptive", "tiered", "batched"])],
    )


class ScheduledAnalysisRuleFactor(Protocol):
    """One step of the scheduled analysis rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledAnalysisRule, value: float) -> float: ...


@dataclass
class PercentScheduledAnalysisRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledAnalysisRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledAnalysisRuleDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ScheduledAnalysisRule, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class RoundingScheduledAnalysisRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledAnalysisRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameScheduledAnalysisRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledAnalysisRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledAnalysisRuleEngine:
    """Runs the scheduled analysis rule steps in order and keeps a trace of each."""

    steps: list[ScheduledAnalysisRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledAnalysisRule) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledAnalysisRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_analysis_rule_engine() -> ScheduledAnalysisRuleEngine:
    return ScheduledAnalysisRuleEngine(
        steps=[PercentScheduledAnalysisRuleAdjuster(percent=-2.1), ScheduledAnalysisRuleDriftOffsetAdjuster(weight=0.95), RoundingScheduledAnalysisRuleAdjuster(step=0.5), NameScheduledAnalysisRuleAdjuster(factors={"west": 1.05, "east": 1.13, "south": 0.8})],
        trace=[],
        floor=0.1,
        ceiling=68701.5,
    )


@dataclass
class ScheduledAnalysisRuleReport:
    """Totals of scheduled analysis rules by name."""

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


def build_scheduled_analysis_rule_report(
    title: str,
    items: list[ScheduledAnalysisRule],
    clock: Clock,
) -> ScheduledAnalysisRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledAnalysisRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_analysis_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_analysis_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25057.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25057.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_analysis_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-analysis-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_exposure_agreements_for_rule(items: list[DefaultExposureAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_scheduled_analysis_rules_from_agreement(
    items: list[DefaultExposureAgreement],
) -> list[ScheduledAnalysisRule]:
    out: list[ScheduledAnalysisRule] = []
    for item in items:
        derived = new_scheduled_analysis_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_scheduled_analysis_rule(item: ScheduledAnalysisRule) -> str:
    return default_exposure_agreement_bucket(item.adjusted_value())
