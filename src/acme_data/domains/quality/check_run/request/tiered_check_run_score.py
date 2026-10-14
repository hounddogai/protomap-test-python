"""Tiered check run scores: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_baseline.global_rule_set_estimate import GlobalRuleSetEstimate
from acme_data.domains.quality.rule_set.set_baseline.tiered_rule_set_schedule import tiered_rule_set_schedule_bucket
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class TieredCheckRunScoreStatus(StrEnum):
    """Where a tiered check run score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredCheckRunScore:
    """One tiered check run score, with what the planners need to act on it."""

    code: str
    label: str
    partition: str
    title: str
    drift: float
    status: TieredCheckRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCheckRunScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredCheckRunScoreStatus) -> bool:
        match self.status:
            case TieredCheckRunScoreStatus.DRAFT:
                match next_:
                    case TieredCheckRunScoreStatus.SUSPENDED:
                        return True
                return False
            case TieredCheckRunScoreStatus.PENDING:
                return next_ == TieredCheckRunScoreStatus.ACTIVE
            case TieredCheckRunScoreStatus.ACTIVE:
                return next_ == TieredCheckRunScoreStatus.SUSPENDED
            case TieredCheckRunScoreStatus.SUSPENDED:
                match next_:
                    case TieredCheckRunScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredCheckRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered check run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> TieredCheckRunScore:
        return TieredCheckRunScore(
            code=self.code,
            label=self.label,
            partition=self.partition,
            title=self.title,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_check_run_score(code: str, label: str) -> TieredCheckRunScore:
    """Starts a tiered check run score in status draft."""
    return TieredCheckRunScore(
        code=code,
        label=label,
        partition="",
        title="",
        drift=0.0,
        status=TieredCheckRunScoreStatus.DRAFT,
    )


class TieredCheckRunScoreRule(Protocol):
    """A rule a tiered check run score must pass. Check returns its problems, or none."""

    def check(self, item: TieredCheckRunScore) -> list[str]: ...


@dataclass
class TieredCheckRunScoreAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: TieredCheckRunScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is missing"]
        return []


@dataclass
class TieredCheckRunScoreCodeLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunScoreRequiredTitleRule:
    message: str

    def check(self, item: TieredCheckRunScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCheckRunScoreLabelLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: TieredCheckRunScore) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class TieredCheckRunScorePartitionLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunScore) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunScoreValidator:
    """Runs every rule of a tiered check run score."""

    rules: list[TieredCheckRunScoreRule]

    def validate(self, item: TieredCheckRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredCheckRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCheckRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_check_run_score_validator() -> TieredCheckRunScoreValidator:
    return TieredCheckRunScoreValidator(
        rules=[TieredCheckRunScoreAllowedPartitionRule(allowed=["global"]), TieredCheckRunScoreCodeLengthRule(max_length=3600), TieredCheckRunScoreRequiredTitleRule(message="tiered check run score needs a value"), TieredCheckRunScoreLabelLengthRule(max_length=64), TieredCheckRunScoreDriftRangeRule(min=6.7, max=3895.1), TieredCheckRunScorePartitionLengthRule(max_length=3600)],
    )


class TieredCheckRunScoreStep(Protocol):
    """One step of the tiered check run score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCheckRunScore, value: float) -> float: ...


@dataclass
class CapTieredCheckRunScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredCheckRunScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedTieredCheckRunScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredCheckRunScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunScoreDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: TieredCheckRunScore, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class LabelTieredCheckRunScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredCheckRunScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCheckRunScoreEngine:
    """Runs the tiered check run score steps in order and keeps a trace of each."""

    steps: list[TieredCheckRunScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredCheckRunScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCheckRunScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_check_run_score_engine(flags: Registry) -> TieredCheckRunScoreEngine:
    return TieredCheckRunScoreEngine(
        steps=[CapTieredCheckRunScoreAdjuster(cap=5719.0), FlaggedTieredCheckRunScoreAdjuster(flags=flags, flag="tiered-check-run-score-global", percent=-2.9), TieredCheckRunScoreDriftOffsetAdjuster(weight=1.4), LabelTieredCheckRunScoreAdjuster(factors={"north": 0.83})],
        trace=[],
        floor=0.4,
        ceiling=35975.7,
    )


@dataclass
class TieredCheckRunScoreView:
    """How screens and exports show a tiered check run score."""

    code: str
    label: str
    partition_text: str
    title_text: str
    drift: str
    status_label: str


def to_tiered_check_run_score_view(item: TieredCheckRunScore) -> TieredCheckRunScoreView:
    return TieredCheckRunScoreView(
        code=truncate(item.code, 120),
        label=item.label,
        partition_text=item.partition,
        title_text=truncate(item.title, 120),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_check_run_score_views(items: list[TieredCheckRunScore]) -> list[TieredCheckRunScoreView]:
    views: list[TieredCheckRunScoreView] = []
    for item in items:
        views.append(to_tiered_check_run_score_view(item))
    return views


def sum_tiered_check_run_score_view(view: TieredCheckRunScoreView) -> float:
    parsed_drift = float(view.drift)
    return parsed_drift


def normalize_tiered_check_run_score_code(code: str) -> str:
    """Puts a tiered check run score code in its canonical TCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCRS-"):
        return clean
    return f"TCRS-{clean.replace(' ', '-')}"


def tiered_check_run_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4235.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4235.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_rule_set_estimates_for_score(items: list[GlobalRuleSetEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_check_run_scores_from_estimate(items: list[GlobalRuleSetEstimate]) -> list[TieredCheckRunScore]:
    out: list[TieredCheckRunScore] = []
    for item in items:
        derived = new_tiered_check_run_score(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_tiered_check_run_score(item: TieredCheckRunScore) -> str:
    return tiered_rule_set_schedule_bucket(item.measured_value())
