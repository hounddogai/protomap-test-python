"""Analysis policies: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.agreement.experiment_agreement import ExperimentAgreement
from acme_data.domains.experimentation.experiment.agreement.experiment_request import experiment_request_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisPolicyStatus(StrEnum):
    """Where a analysis policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AnalysisPolicy:
    """A analysis policy. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    unit: str
    accuracy: float
    name: str
    status: AnalysisPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AnalysisPolicyStatus) -> bool:
        match self.status:
            case AnalysisPolicyStatus.OPEN:
                return next_ == AnalysisPolicyStatus.IN_REVIEW or next_ == AnalysisPolicyStatus.REOPENED
            case AnalysisPolicyStatus.IN_REVIEW:
                return next_ == AnalysisPolicyStatus.RESOLVED
            case AnalysisPolicyStatus.RESOLVED:
                return next_ == AnalysisPolicyStatus.REOPENED or next_ == AnalysisPolicyStatus.ARCHIVED
            case AnalysisPolicyStatus.REOPENED:
                return next_ == AnalysisPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: AnalysisPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_load(self) -> float:
        return round(self.accuracy * self.score, 2)

    def copy(self) -> AnalysisPolicy:
        return AnalysisPolicy(
            code=self.code,
            title=self.title,
            score=self.score,
            unit=self.unit,
            accuracy=self.accuracy,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_analysis_policy(code: str, title: str) -> AnalysisPolicy:
    """Starts a analysis policy in status open."""
    return AnalysisPolicy(
        code=code,
        title=title,
        score=0.0,
        unit="",
        accuracy=0.0,
        name="",
        status=AnalysisPolicyStatus.OPEN,
    )


class AnalysisPolicyRule(Protocol):
    """A rule a analysis policy must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisPolicy) -> list[str]: ...


@dataclass
class AnalysisPolicyAllowedUnitRule:
    allowed: list[str]

    def check(self, item: AnalysisPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is missing"]
        return []


@dataclass
class AnalysisPolicyCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisPolicyUnitLengthRule:
    max_length: int

    def check(self, item: AnalysisPolicy) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisPolicyTitleLengthRule:
    max_length: int

    def check(self, item: AnalysisPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisPolicyCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisPolicyValidator:
    """Runs every rule of a analysis policy."""

    rules: list[AnalysisPolicyRule]

    def validate(self, item: AnalysisPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_policy_validator() -> AnalysisPolicyValidator:
    return AnalysisPolicyValidator(
        rules=[AnalysisPolicyAllowedUnitRule(allowed=["batched"]), AnalysisPolicyCodeLengthRule(max_length=3600), AnalysisPolicyUnitLengthRule(max_length=1000), AnalysisPolicyTitleLengthRule(max_length=16), AnalysisPolicyCodePrefixRule(prefix="REF")],
    )


class AnalysisPolicyStep(Protocol):
    """One step of the analysis policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisPolicy, value: float) -> float: ...


@dataclass
class PercentAnalysisPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAnalysisPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAnalysisPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAnalysisPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitAnalysisPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AnalysisPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AnalysisPolicyEngine:
    """Runs the analysis policy steps in order and keeps a trace of each."""

    steps: list[AnalysisPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AnalysisPolicy) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[AnalysisPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_analysis_policy_engine() -> AnalysisPolicyEngine:
    return AnalysisPolicyEngine(
        steps=[PercentAnalysisPolicyAdjuster(percent=17.8), RoundingAnalysisPolicyAdjuster(step=5.0), CapAnalysisPolicyAdjuster(cap=41971.0), MinimumAnalysisPolicyAdjuster(minimum=30.8), UnitAnalysisPolicyAdjuster(factors={"east": 0.83})],
        trace=[],
        floor=3.8,
        ceiling=51364.0,
    )


@dataclass
class AnalysisPolicyView:
    """How screens and exports show a analysis policy."""

    code: str
    title_text: str
    score: str
    unit: str
    accuracy_text: str
    name: str
    status_label: str


def to_analysis_policy_view(item: AnalysisPolicy) -> AnalysisPolicyView:
    return AnalysisPolicyView(
        code=truncate(item.code, 40),
        title_text=item.title,
        score=format(item.score, ".2f"),
        unit=item.unit,
        accuracy_text=format(item.accuracy, ".2f"),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_analysis_policy_views(items: list[AnalysisPolicy]) -> list[AnalysisPolicyView]:
    views: list[AnalysisPolicyView] = []
    for item in items:
        views.append(to_analysis_policy_view(item))
    return views


def sum_analysis_policy_view(view: AnalysisPolicyView) -> float:
    parsed_score = float(view.score)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_score + parsed_accuracy


@dataclass
class AnalysisPolicyReport:
    """Totals of analysis policies by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_analysis_policy_report(title: str, items: list[AnalysisPolicy], clock: Clock) -> AnalysisPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_analysis_policy_code(code: str) -> str:
    """Puts a analysis policy code in its canonical AP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AP-"):
        return clean
    return f"AP-{clean.replace(' ', '-')}"


def analysis_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91231.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91231.0:
            break
        spent += amount
        accepted += 1
    return accepted


def analysis_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_experiment_agreements_for_policy(items: list[ExperimentAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_analysis_policies_from_agreement(items: list[ExperimentAgreement]) -> list[AnalysisPolicy]:
    out: list[AnalysisPolicy] = []
    for item in items:
        derived = new_analysis_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_analysis_policy(item: AnalysisPolicy) -> str:
    return experiment_request_bucket(item.adjusted_load())
