"""Regional analysis rules: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_metric.rolling_analysis_segment import (
    rolling_analysis_segment_bucket,
)
from acme_data.domains.experimentation.analysis.analysis_metric.tiered_analysis_metric import TieredAnalysisMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalAnalysisRuleStatus(StrEnum):
    """Where a regional analysis rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalAnalysisRule:
    """One regional analysis rule, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    drift: float
    description: str
    status: RegionalAnalysisRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAnalysisRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalAnalysisRuleStatus) -> bool:
        match self.status:
            case RegionalAnalysisRuleStatus.CREATED:
                return next_ == RegionalAnalysisRuleStatus.RETIRED
            case RegionalAnalysisRuleStatus.VALIDATED:
                match next_:
                    case RegionalAnalysisRuleStatus.RETIRED:
                        return True
                return False
            case RegionalAnalysisRuleStatus.PUBLISHED:
                match next_:
                    case RegionalAnalysisRuleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalAnalysisRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional analysis rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.drift * self.margin, 2)

    def copy(self) -> RegionalAnalysisRule:
        return RegionalAnalysisRule(
            code=self.code,
            name=self.name,
            margin=self.margin,
            drift=self.drift,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_analysis_rule(code: str, name: str) -> RegionalAnalysisRule:
    """Starts a regional analysis rule in status created."""
    return RegionalAnalysisRule(
        code=code,
        name=name,
        margin=0.0,
        drift=0.0,
        description="",
        status=RegionalAnalysisRuleStatus.CREATED,
    )


class RegionalAnalysisRuleRule(Protocol):
    """A rule a regional analysis rule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalAnalysisRule) -> list[str]: ...


@dataclass
class RegionalAnalysisRuleRequiredDescriptionRule:
    message: str

    def check(self, item: RegionalAnalysisRule) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAnalysisRuleRequiredNameRule:
    message: str

    def check(self, item: RegionalAnalysisRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAnalysisRuleDescriptionLengthRule:
    max_length: int

    def check(self, item: RegionalAnalysisRule) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalAnalysisRuleRequiredCodeRule:
    message: str

    def check(self, item: RegionalAnalysisRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAnalysisRuleMarginRangeRule:
    min: float
    max: float

    def check(self, item: RegionalAnalysisRule) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalAnalysisRuleValidator:
    """Runs every rule of a regional analysis rule."""

    rules: list[RegionalAnalysisRuleRule]

    def validate(self, item: RegionalAnalysisRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalAnalysisRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalAnalysisRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_analysis_rule_validator() -> RegionalAnalysisRuleValidator:
    return RegionalAnalysisRuleValidator(
        rules=[RegionalAnalysisRuleRequiredDescriptionRule(message="regional analysis rule needs an entry"), RegionalAnalysisRuleRequiredNameRule(message="regional analysis rule needs an entry"), RegionalAnalysisRuleDescriptionLengthRule(max_length=64), RegionalAnalysisRuleRequiredCodeRule(message="regional analysis rule needs an entry"), RegionalAnalysisRuleMarginRangeRule(min=7.3, max=2743.9)],
    )


class RegionalAnalysisRuleStep(Protocol):
    """One step of the regional analysis rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAnalysisRule, value: float) -> float: ...


@dataclass
class NameRegionalAnalysisRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalAnalysisRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalAnalysisRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalAnalysisRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalAnalysisRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalAnalysisRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalAnalysisRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalAnalysisRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalAnalysisRuleDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: RegionalAnalysisRule, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredRegionalAnalysisRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalAnalysisRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalAnalysisRuleEngine:
    """Runs the regional analysis rule steps in order and keeps a trace of each."""

    steps: list[RegionalAnalysisRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalAnalysisRule) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalAnalysisRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_analysis_rule_engine() -> RegionalAnalysisRuleEngine:
    return RegionalAnalysisRuleEngine(
        steps=[NameRegionalAnalysisRuleAdjuster(factors={"east": 1.01}), PercentRegionalAnalysisRuleAdjuster(percent=-13.2), RoundingRegionalAnalysisRuleAdjuster(step=0.25), CapRegionalAnalysisRuleAdjuster(cap=35935.0), RegionalAnalysisRuleDriftOffsetAdjuster(weight=1.5), TieredRegionalAnalysisRuleAdjuster(bounds=[4123.0, 7297.0], rates=[0.88, 0.89])],
        trace=[],
        floor=1.7,
        ceiling=71364.4,
    )


@dataclass
class RegionalAnalysisRuleView:
    """How screens and exports show a regional analysis rule."""

    code: str
    name: str
    margin_text: str
    drift: str
    description: str
    status_label: str


def to_regional_analysis_rule_view(item: RegionalAnalysisRule) -> RegionalAnalysisRuleView:
    return RegionalAnalysisRuleView(
        code=truncate(item.code, 64),
        name=item.name,
        margin_text=format(item.margin, ".2f"),
        drift=format(item.drift, ".2f"),
        description=truncate(item.description, 80),
        status_label=f"{item.status}".upper(),
    )


def to_regional_analysis_rule_views(items: list[RegionalAnalysisRule]) -> list[RegionalAnalysisRuleView]:
    views: list[RegionalAnalysisRuleView] = []
    for item in items:
        views.append(to_regional_analysis_rule_view(item))
    return views


def sum_regional_analysis_rule_view(view: RegionalAnalysisRuleView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_drift = float(view.drift)
    return parsed_margin + parsed_drift


@dataclass
class RegionalAnalysisRuleReport:
    """Totals of regional analysis rules by name."""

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


def build_regional_analysis_rule_report(
    title: str,
    items: list[RegionalAnalysisRule],
    clock: Clock,
) -> RegionalAnalysisRuleReport:
    groups: dict[str, list[RegionalAnalysisRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalAnalysisRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RegionalAnalysisRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_analysis_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62575.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62575.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_analysis_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_tiered_analysis_metrics_for_rule(items: list[TieredAnalysisMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_regional_analysis_rules_from_metric(items: list[TieredAnalysisMetric]) -> list[RegionalAnalysisRule]:
    out: list[RegionalAnalysisRule] = []
    for item in items:
        derived = new_regional_analysis_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_regional_analysis_rule(item: RegionalAnalysisRule) -> str:
    return rolling_analysis_segment_bucket(item.net_total())
