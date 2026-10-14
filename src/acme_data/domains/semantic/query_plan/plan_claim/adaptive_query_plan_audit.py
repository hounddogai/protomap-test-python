"""Adaptive query plan audits: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveQueryPlanAuditStatus(StrEnum):
    """Where a adaptive query plan audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveQueryPlanAudit:
    """One adaptive query plan audit, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    ratio: float
    accuracy: float
    dataset_id: str
    status: AdaptiveQueryPlanAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQueryPlanAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQueryPlanAuditStatus) -> bool:
        match self.status:
            case AdaptiveQueryPlanAuditStatus.OPEN:
                return next_ == AdaptiveQueryPlanAuditStatus.RESOLVED
            case AdaptiveQueryPlanAuditStatus.IN_REVIEW:
                match next_:
                    case AdaptiveQueryPlanAuditStatus.RESOLVED | AdaptiveQueryPlanAuditStatus.REOPENED:
                        return True
                return False
            case AdaptiveQueryPlanAuditStatus.RESOLVED:
                match next_:
                    case AdaptiveQueryPlanAuditStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveQueryPlanAuditStatus.REOPENED:
                return next_ == AdaptiveQueryPlanAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveQueryPlanAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive query plan audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive query plan audit'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.drift + self.ratio, 2)

    def copy(self) -> AdaptiveQueryPlanAudit:
        return AdaptiveQueryPlanAudit(
            code=self.code,
            name=self.name,
            drift=self.drift,
            ratio=self.ratio,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_query_plan_audit(code: str, name: str) -> AdaptiveQueryPlanAudit:
    """Starts a adaptive query plan audit in status open."""
    return AdaptiveQueryPlanAudit(
        code=code,
        name=name,
        drift=0.0,
        ratio=0.0,
        accuracy=0.0,
        dataset_id="",
        status=AdaptiveQueryPlanAuditStatus.OPEN,
    )


class AdaptiveQueryPlanAuditRule(Protocol):
    """A rule a adaptive query plan audit must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQueryPlanAudit) -> list[str]: ...


@dataclass
class AdaptiveQueryPlanAuditCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveQueryPlanAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveQueryPlanAuditRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveQueryPlanAudit) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveQueryPlanAuditAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveQueryPlanAudit) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveQueryPlanAuditDatasetIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveQueryPlanAudit) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQueryPlanAuditValidator:
    """Runs every rule of a adaptive query plan audit."""

    rules: list[AdaptiveQueryPlanAuditRule]

    def validate(self, item: AdaptiveQueryPlanAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveQueryPlanAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQueryPlanAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_query_plan_audit_validator() -> AdaptiveQueryPlanAuditValidator:
    return AdaptiveQueryPlanAuditValidator(
        rules=[AdaptiveQueryPlanAuditCodePrefixRule(prefix="Q"), AdaptiveQueryPlanAuditRatioRangeRule(min=5.2, max=1084.2), AdaptiveQueryPlanAuditAccuracyRangeRule(min=1.9, max=3135.9), AdaptiveQueryPlanAuditDatasetIdLengthRule(max_length=16)],
    )


class AdaptiveQueryPlanAuditFactor(Protocol):
    """One step of the adaptive query plan audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQueryPlanAudit, value: float) -> float: ...


@dataclass
class NameAdaptiveQueryPlanAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveQueryPlanAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveQueryPlanAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveQueryPlanAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveQueryPlanAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveQueryPlanAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptiveQueryPlanAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveQueryPlanAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveQueryPlanAuditEngine:
    """Runs the adaptive query plan audit steps in order and keeps a trace of each."""

    steps: list[AdaptiveQueryPlanAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveQueryPlanAudit) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveQueryPlanAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_query_plan_audit_engine() -> AdaptiveQueryPlanAuditEngine:
    return AdaptiveQueryPlanAuditEngine(
        steps=[NameAdaptiveQueryPlanAuditAdjuster(factors={"south": 0.98, "retail": 0.8, "west": 0.78}), TieredAdaptiveQueryPlanAuditAdjuster(bounds=[611.0, 9235.0], rates=[1.04, 1.06]), CapAdaptiveQueryPlanAuditAdjuster(cap=41691.0), RoundingAdaptiveQueryPlanAuditAdjuster(step=0.1)],
        trace=[],
        floor=4.5,
        ceiling=99417.4,
    )


@dataclass
class AdaptiveQueryPlanAuditView:
    """How screens and exports show a adaptive query plan audit."""

    code: str
    name: str
    drift: str
    ratio: str
    accuracy_text: str
    dataset_id: str
    status_label: str


def to_adaptive_query_plan_audit_view(item: AdaptiveQueryPlanAudit) -> AdaptiveQueryPlanAuditView:
    return AdaptiveQueryPlanAuditView(
        code=truncate(item.code, 40),
        name=item.name,
        drift=format(item.drift, ".2f"),
        ratio=format(item.ratio, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        dataset_id=truncate(item.dataset_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_query_plan_audit_views(items: list[AdaptiveQueryPlanAudit]) -> list[AdaptiveQueryPlanAuditView]:
    views: list[AdaptiveQueryPlanAuditView] = []
    for item in items:
        views.append(to_adaptive_query_plan_audit_view(item))
    return views


def sum_adaptive_query_plan_audit_view(view: AdaptiveQueryPlanAuditView) -> float:
    parsed_drift = float(view.drift)
    parsed_ratio = float(view.ratio)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_drift + parsed_ratio + parsed_accuracy


@dataclass
class AdaptiveQueryPlanAuditReport:
    """Totals of adaptive query plan audits by name."""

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


def build_adaptive_query_plan_audit_report(
    title: str,
    items: list[AdaptiveQueryPlanAudit],
    clock: Clock,
) -> AdaptiveQueryPlanAuditReport:
    groups: dict[str, list[AdaptiveQueryPlanAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveQueryPlanAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return AdaptiveQueryPlanAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_adaptive_query_plan_audit_code(code: str) -> str:
    """Puts a adaptive query plan audit code in its canonical AQPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AQPA-"):
        return clean
    return f"AQPA-{clean.replace(' ', '-')}"


def adaptive_query_plan_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_adaptive_query_plan_audit(score: float) -> str:
    """Names the band a adaptive query plan audit score falls in."""
    if score < 66.9:
        return "critical"
    if score < 86.4:
        return "low"
    if score < 90.1:
        return "elevated"
    if score < 95.3:
        return "medium"
    return "watch"


def adaptive_query_plan_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
