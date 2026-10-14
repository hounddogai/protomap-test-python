"""Topic budgets: the record, its validation rules, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.score.partition_plan_score import (
    PartitionPlanScore,
    normalize_partition_plan_score_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicBudgetStatus(StrEnum):
    """Where a topic budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TopicBudget:
    """One topic budget, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    expires_at: int
    budget: float
    sample_rate: float
    locale: str
    duration_minutes: int
    priority: int
    cost: float
    status: TopicBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TopicBudgetStatus) -> bool:
        match self.status:
            case TopicBudgetStatus.IDLE:
                return next_ == TopicBudgetStatus.READY
            case TopicBudgetStatus.WARMING:
                return next_ == TopicBudgetStatus.STOPPED
            case TopicBudgetStatus.READY:
                return next_ == TopicBudgetStatus.DRAINING
            case TopicBudgetStatus.DRAINING:
                return next_ == TopicBudgetStatus.STOPPED
        return False

    def move_to(self, next_: TopicBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'topic budget'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.sample_rate * float(self.expires_at), 2)

    def copy(self) -> TopicBudget:
        return TopicBudget(
            code=self.code,
            label=self.label,
            title=self.title,
            expires_at=self.expires_at,
            budget=self.budget,
            sample_rate=self.sample_rate,
            locale=self.locale,
            duration_minutes=self.duration_minutes,
            priority=self.priority,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_topic_budget(code: str, label: str) -> TopicBudget:
    """Starts a topic budget in status idle."""
    return TopicBudget(
        code=code,
        label=label,
        title="",
        expires_at=0,
        budget=0.0,
        sample_rate=0.0,
        locale="",
        duration_minutes=0,
        priority=0,
        cost=0.0,
        status=TopicBudgetStatus.IDLE,
    )


class TopicBudgetRule(Protocol):
    """A rule a topic budget must pass. Check returns its problems, or none."""

    def check(self, item: TopicBudget) -> list[str]: ...


@dataclass
class TopicBudgetRequiredLocaleRule:
    message: str

    def check(self, item: TopicBudget) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicBudgetBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TopicBudget) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicBudgetDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: TopicBudget) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicBudgetValidator:
    """Runs every rule of a topic budget."""

    rules: list[TopicBudgetRule]

    def validate(self, item: TopicBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_budget_validator() -> TopicBudgetValidator:
    return TopicBudgetValidator(
        rules=[TopicBudgetRequiredLocaleRule(message="topic budget needs an entry"), TopicBudgetBudgetRangeRule(min=3.8, max=971.7), TopicBudgetDurationMinutesRangeRule(min=1000, max=86400)],
    )


@dataclass
class TopicBudgetView:
    """How screens and exports show a topic budget."""

    code_text: str
    label: str
    title: str
    expires_at: str
    budget: str
    sample_rate_text: str
    locale: str
    duration_minutes: str
    priority: str
    cost: str
    status_label: str


def to_topic_budget_view(item: TopicBudget) -> TopicBudgetView:
    return TopicBudgetView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 40),
        title=item.title,
        expires_at=str(item.expires_at),
        budget=format(item.budget, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        locale=item.locale,
        duration_minutes=str(item.duration_minutes),
        priority=str(item.priority),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_topic_budget_views(items: list[TopicBudget]) -> list[TopicBudgetView]:
    views: list[TopicBudgetView] = []
    for item in items:
        views.append(to_topic_budget_view(item))
    return views


def sum_topic_budget_view(view: TopicBudgetView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_budget = float(view.budget)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_expires_at) + parsed_budget + parsed_sample_rate


@dataclass
class TopicBudgetReport:
    """Totals of topic budgets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_topic_budget_report(title: str, items: list[TopicBudget], clock: Clock) -> TopicBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return TopicBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_topic_budget(score: float) -> str:
    """Names the band a topic budget score falls in."""
    if score < 16.7:
        return "high"
    if score < 26.0:
        return "elevated"
    if score < 63.2:
        return "critical"
    if score < 92.6:
        return "minimal"
    return "watch"


def merge_topic_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_partition_plan_scores_for_budget(items: list[PartitionPlanScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_topic_budgets_from_score(items: list[PartitionPlanScore]) -> list[TopicBudget]:
    out: list[TopicBudget] = []
    for item in items:
        derived = new_topic_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_topic_budget(item: TopicBudget) -> str:
    return normalize_partition_plan_score_code(item.code)
