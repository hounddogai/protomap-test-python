"""Legacy partition plan budgets: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.schedule.scheduled_replay_schedule import (
    ScheduledReplaySchedule,
    classify_scheduled_replay_schedule,
)
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyPartitionPlanBudgetStatus(StrEnum):
    """Where a legacy partition plan budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyPartitionPlanBudget:
    """A legacy partition plan budget as the partition plan team keeps it."""

    code: str
    name: str
    reviewer: str
    label: str
    timezone: str
    score: float
    status: LegacyPartitionPlanBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPartitionPlanBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyPartitionPlanBudgetStatus) -> bool:
        match self.status:
            case LegacyPartitionPlanBudgetStatus.REQUESTED:
                return next_ == LegacyPartitionPlanBudgetStatus.GRANTED or next_ == LegacyPartitionPlanBudgetStatus.EXPIRED
            case LegacyPartitionPlanBudgetStatus.GRANTED:
                return next_ == LegacyPartitionPlanBudgetStatus.EXPIRED
            case LegacyPartitionPlanBudgetStatus.REVOKED:
                return next_ == LegacyPartitionPlanBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyPartitionPlanBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy partition plan budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LegacyPartitionPlanBudget:
        return LegacyPartitionPlanBudget(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            label=self.label,
            timezone=self.timezone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_partition_plan_budget(code: str, name: str) -> LegacyPartitionPlanBudget:
    """Starts a legacy partition plan budget in status requested."""
    return LegacyPartitionPlanBudget(
        code=code,
        name=name,
        reviewer="",
        label="",
        timezone="",
        score=0.0,
        status=LegacyPartitionPlanBudgetStatus.REQUESTED,
    )


class LegacyPartitionPlanBudgetRule(Protocol):
    """A rule a legacy partition plan budget must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPartitionPlanBudget) -> list[str]: ...


@dataclass
class LegacyPartitionPlanBudgetNameLengthRule:
    max_length: int

    def check(self, item: LegacyPartitionPlanBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPartitionPlanBudgetAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: LegacyPartitionPlanBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is duplicated"]
        return []


@dataclass
class LegacyPartitionPlanBudgetScoreRangeRule:
    min: float
    max: float

    def check(self, item: LegacyPartitionPlanBudget) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class LegacyPartitionPlanBudgetRequiredLabelRule:
    message: str

    def check(self, item: LegacyPartitionPlanBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyPartitionPlanBudgetValidator:
    """Runs every rule of a legacy partition plan budget."""

    rules: list[LegacyPartitionPlanBudgetRule]

    def validate(self, item: LegacyPartitionPlanBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPartitionPlanBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPartitionPlanBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_partition_plan_budget_validator() -> LegacyPartitionPlanBudgetValidator:
    return LegacyPartitionPlanBudgetValidator(
        rules=[LegacyPartitionPlanBudgetNameLengthRule(max_length=86400), LegacyPartitionPlanBudgetAllowedTimezoneRule(allowed=["lenient", "batched"]), LegacyPartitionPlanBudgetScoreRangeRule(min=5.0, max=3483.8), LegacyPartitionPlanBudgetRequiredLabelRule(message="legacy partition plan budget needs an entry")],
    )


class LegacyPartitionPlanBudgetAdjuster(Protocol):
    """One step of the legacy partition plan budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPartitionPlanBudget, value: float) -> float: ...


@dataclass
class CapLegacyPartitionPlanBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyPartitionPlanBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyPartitionPlanBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyPartitionPlanBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyPartitionPlanBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyPartitionPlanBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLegacyPartitionPlanBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyPartitionPlanBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyPartitionPlanBudgetEngine:
    """Runs the legacy partition plan budget steps in order and keeps a trace of each."""

    steps: list[LegacyPartitionPlanBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyPartitionPlanBudget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyPartitionPlanBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_partition_plan_budget_engine() -> LegacyPartitionPlanBudgetEngine:
    return LegacyPartitionPlanBudgetEngine(
        steps=[CapLegacyPartitionPlanBudgetAdjuster(cap=17446.0), PercentLegacyPartitionPlanBudgetAdjuster(percent=12.2), RoundingLegacyPartitionPlanBudgetAdjuster(step=5.0), MinimumLegacyPartitionPlanBudgetAdjuster(minimum=8.7)],
        trace=[],
        floor=3.5,
        ceiling=55590.1,
    )


@dataclass
class LegacyPartitionPlanBudgetView:
    """How screens and exports show a legacy partition plan budget."""

    code_text: str
    name_text: str
    reviewer: str
    label: str
    timezone_text: str
    score_text: str
    status_label: str


def to_legacy_partition_plan_budget_view(item: LegacyPartitionPlanBudget) -> LegacyPartitionPlanBudgetView:
    return LegacyPartitionPlanBudgetView(
        code_text=truncate(item.code, 120),
        name_text=truncate(item.name, 120),
        reviewer=truncate(item.reviewer, 120),
        label=truncate(item.label, 120),
        timezone_text=item.timezone,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_partition_plan_budget_views(
    items: list[LegacyPartitionPlanBudget],
) -> list[LegacyPartitionPlanBudgetView]:
    views: list[LegacyPartitionPlanBudgetView] = []
    for item in items:
        views.append(to_legacy_partition_plan_budget_view(item))
    return views


def sum_legacy_partition_plan_budget_view(view: LegacyPartitionPlanBudgetView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


def legacy_partition_plan_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def legacy_partition_plan_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_legacy_partition_plan_budget_code(code: str) -> str:
    """Puts a legacy partition plan budget code in its canonical LPPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPPB-"):
        return clean
    return f"LPPB-{clean.replace(' ', '-')}"


def summarize_scheduled_replay_schedules_for_budget(items: list[ScheduledReplaySchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_legacy_partition_plan_budgets_from_schedule(
    items: list[ScheduledReplaySchedule],
) -> list[LegacyPartitionPlanBudget]:
    out: list[LegacyPartitionPlanBudget] = []
    for item in items:
        derived = new_legacy_partition_plan_budget(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_legacy_partition_plan_budget(item: LegacyPartitionPlanBudget) -> str:
    return classify_scheduled_replay_schedule(item.measured_value())
