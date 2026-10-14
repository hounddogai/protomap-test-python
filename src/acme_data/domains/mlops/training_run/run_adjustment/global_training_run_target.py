"""Global training run targets: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.manifests.feature_view_preference import FeatureViewPreference
from acme_data.domains.mlops.feature_view.manifests.weighted_feature_view_ledger import (
    weighted_feature_view_ledger_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalTrainingRunTargetStatus(StrEnum):
    """Where a global training run target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalTrainingRunTarget:
    """The record of a global training run target and its current status."""

    code: str
    name: str
    unit: str
    segment: str
    tags: list[str]
    score: float
    status: GlobalTrainingRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTrainingRunTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalTrainingRunTargetStatus) -> bool:
        match self.status:
            case GlobalTrainingRunTargetStatus.NEW:
                return next_ == GlobalTrainingRunTargetStatus.QUEUED
            case GlobalTrainingRunTargetStatus.QUEUED:
                match next_:
                    case GlobalTrainingRunTargetStatus.RUNNING | GlobalTrainingRunTargetStatus.FAILED:
                        return True
                return False
            case GlobalTrainingRunTargetStatus.RUNNING:
                return next_ == GlobalTrainingRunTargetStatus.DONE or next_ == GlobalTrainingRunTargetStatus.FAILED
            case GlobalTrainingRunTargetStatus.DONE:
                match next_:
                    case GlobalTrainingRunTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTrainingRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global training run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global training run target'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> GlobalTrainingRunTarget:
        return GlobalTrainingRunTarget(
            code=self.code,
            name=self.name,
            unit=self.unit,
            segment=self.segment,
            tags=self.tags,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_training_run_target(code: str, name: str) -> GlobalTrainingRunTarget:
    """Starts a global training run target in status new."""
    return GlobalTrainingRunTarget(
        code=code,
        name=name,
        unit="",
        segment="",
        tags=[],
        score=0.0,
        status=GlobalTrainingRunTargetStatus.NEW,
    )


class GlobalTrainingRunTargetRule(Protocol):
    """A rule a global training run target must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTrainingRunTarget) -> list[str]: ...


@dataclass
class GlobalTrainingRunTargetRequiredSegmentRule:
    message: str

    def check(self, item: GlobalTrainingRunTarget) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTrainingRunTargetRequiredCodeRule:
    message: str

    def check(self, item: GlobalTrainingRunTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTrainingRunTargetCodeLengthRule:
    max_length: int

    def check(self, item: GlobalTrainingRunTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTrainingRunTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalTrainingRunTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class GlobalTrainingRunTargetTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalTrainingRunTarget) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalTrainingRunTargetScoreRangeRule:
    min: float
    max: float

    def check(self, item: GlobalTrainingRunTarget) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class GlobalTrainingRunTargetValidator:
    """Runs every rule of a global training run target."""

    rules: list[GlobalTrainingRunTargetRule]

    def validate(self, item: GlobalTrainingRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTrainingRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTrainingRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_training_run_target_validator() -> GlobalTrainingRunTargetValidator:
    return GlobalTrainingRunTargetValidator(
        rules=[GlobalTrainingRunTargetRequiredSegmentRule(message="global training run target needs an entry"), GlobalTrainingRunTargetRequiredCodeRule(message="global training run target needs a value"), GlobalTrainingRunTargetCodeLengthRule(max_length=32), GlobalTrainingRunTargetAllowedCodeRule(allowed=[]), GlobalTrainingRunTargetTagsLimitRule(max_count=16, banned=[]), GlobalTrainingRunTargetScoreRangeRule(min=0.5, max=4355.4)],
    )


class GlobalTrainingRunTargetFactor(Protocol):
    """One step of the global training run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTrainingRunTarget, value: float) -> float: ...


@dataclass
class PercentGlobalTrainingRunTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalTrainingRunTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalTrainingRunTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalTrainingRunTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalTrainingRunTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalTrainingRunTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitGlobalTrainingRunTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: GlobalTrainingRunTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalTrainingRunTargetScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: GlobalTrainingRunTarget, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class GlobalTrainingRunTargetEngine:
    """Runs the global training run target steps in order and keeps a trace of each."""

    steps: list[GlobalTrainingRunTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalTrainingRunTarget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalTrainingRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_training_run_target_engine() -> GlobalTrainingRunTargetEngine:
    return GlobalTrainingRunTargetEngine(
        steps=[PercentGlobalTrainingRunTargetAdjuster(percent=-10.9), MinimumGlobalTrainingRunTargetAdjuster(minimum=37.8), CapGlobalTrainingRunTargetAdjuster(cap=44132.0), UnitGlobalTrainingRunTargetAdjuster(factors={"east": 1.01}), GlobalTrainingRunTargetScoreOffsetAdjuster(weight=0.05)],
        trace=[],
        floor=3.7,
        ceiling=25734.5,
    )


@dataclass
class GlobalTrainingRunTargetView:
    """How screens and exports show a global training run target."""

    code_text: str
    name: str
    unit: str
    segment: str
    score_text: str
    status_label: str


def to_global_training_run_target_view(item: GlobalTrainingRunTarget) -> GlobalTrainingRunTargetView:
    return GlobalTrainingRunTargetView(
        code_text=truncate(item.code, 64),
        name=item.name,
        unit=item.unit,
        segment=item.segment,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_training_run_target_views(items: list[GlobalTrainingRunTarget]) -> list[GlobalTrainingRunTargetView]:
    views: list[GlobalTrainingRunTargetView] = []
    for item in items:
        views.append(to_global_training_run_target_view(item))
    return views


def sum_global_training_run_target_view(view: GlobalTrainingRunTargetView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class GlobalTrainingRunTargetReport:
    """Totals of global training run targets by unit."""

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


def build_global_training_run_target_report(
    title: str,
    items: list[GlobalTrainingRunTarget],
    clock: Clock,
) -> GlobalTrainingRunTargetReport:
    groups: dict[str, list[GlobalTrainingRunTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalTrainingRunTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GlobalTrainingRunTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_training_run_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_training_run_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def global_training_run_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63014.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63014.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_feature_view_preferences_for_target(items: list[FeatureViewPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_global_training_run_targets_from_preference(
    items: list[FeatureViewPreference],
) -> list[GlobalTrainingRunTarget]:
    out: list[GlobalTrainingRunTarget] = []
    for item in items:
        derived = new_global_training_run_target(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_global_training_run_target(item: GlobalTrainingRunTarget) -> str:
    return weighted_feature_view_ledger_bucket(item.measured_value())
