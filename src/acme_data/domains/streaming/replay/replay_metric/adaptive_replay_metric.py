"""Adaptive replay metrics: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_checkpoint.consumer_lag_milestone import (
    ConsumerLagMilestone,
    classify_consumer_lag_milestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveReplayMetricStatus(StrEnum):
    """Where a adaptive replay metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveReplayMetric:
    """A adaptive replay metric as the replay team keeps it."""

    code: str
    label: str
    archived: bool
    attributes: dict[str, str]
    owner_team: str
    score: float
    status: AdaptiveReplayMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveReplayMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveReplayMetricStatus) -> bool:
        match self.status:
            case AdaptiveReplayMetricStatus.PROPOSED:
                return next_ == AdaptiveReplayMetricStatus.WITHDRAWN
            case AdaptiveReplayMetricStatus.APPROVED:
                match next_:
                    case AdaptiveReplayMetricStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveReplayMetricStatus.REJECTED:
                return next_ == AdaptiveReplayMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveReplayMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive replay metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> AdaptiveReplayMetric:
        return AdaptiveReplayMetric(
            code=self.code,
            label=self.label,
            archived=self.archived,
            attributes=self.attributes,
            owner_team=self.owner_team,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_replay_metric(code: str, label: str) -> AdaptiveReplayMetric:
    """Starts a adaptive replay metric in status proposed."""
    return AdaptiveReplayMetric(
        code=code,
        label=label,
        archived=False,
        attributes={},
        owner_team="",
        score=0.0,
        status=AdaptiveReplayMetricStatus.PROPOSED,
    )


class AdaptiveReplayMetricRule(Protocol):
    """A rule a adaptive replay metric must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveReplayMetric) -> list[str]: ...


@dataclass
class AdaptiveReplayMetricArchivedGuardRule:
    limit: float

    def check(self, item: AdaptiveReplayMetric) -> list[str]:
        if item.archived and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while archived"]
        return []


@dataclass
class AdaptiveReplayMetricOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AdaptiveReplayMetric) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveReplayMetricRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveReplayMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveReplayMetricLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveReplayMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveReplayMetricRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveReplayMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveReplayMetricValidator:
    """Runs every rule of a adaptive replay metric."""

    rules: list[AdaptiveReplayMetricRule]

    def validate(self, item: AdaptiveReplayMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveReplayMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveReplayMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_replay_metric_validator() -> AdaptiveReplayMetricValidator:
    return AdaptiveReplayMetricValidator(
        rules=[AdaptiveReplayMetricArchivedGuardRule(limit=5.2), AdaptiveReplayMetricOwnerTeamLengthRule(max_length=16), AdaptiveReplayMetricRequiredLabelRule(message="adaptive replay metric needs this field"), AdaptiveReplayMetricLabelLengthRule(max_length=80), AdaptiveReplayMetricRequiredCodeRule(message="adaptive replay metric needs this field")],
    )


@dataclass
class AdaptiveReplayMetricView:
    """How screens and exports show a adaptive replay metric."""

    code_text: str
    label_text: str
    archived_text: str
    owner_team: str
    score: str
    status_label: str


def to_adaptive_replay_metric_view(item: AdaptiveReplayMetric) -> AdaptiveReplayMetricView:
    return AdaptiveReplayMetricView(
        code_text=item.code,
        label_text=item.label,
        archived_text=f"{item.archived}",
        owner_team=truncate(item.owner_team, 120),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_replay_metric_views(items: list[AdaptiveReplayMetric]) -> list[AdaptiveReplayMetricView]:
    views: list[AdaptiveReplayMetricView] = []
    for item in items:
        views.append(to_adaptive_replay_metric_view(item))
    return views


def sum_adaptive_replay_metric_view(view: AdaptiveReplayMetricView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class AdaptiveReplayMetricReport:
    """Totals of adaptive replay metrics by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_adaptive_replay_metric_report(
    title: str,
    items: list[AdaptiveReplayMetric],
    clock: Clock,
) -> AdaptiveReplayMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveReplayMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_replay_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54613.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54613.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_replay_metric(score: float) -> str:
    """Names the band a adaptive replay metric score falls in."""
    if score < 41.4:
        return "minimal"
    if score < 75.3:
        return "watch"
    if score < 94.2:
        return "elevated"
    return "low"


def adaptive_replay_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_consumer_lag_milestones_for_metric(items: list[ConsumerLagMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_replay_metrics_from_milestone(items: list[ConsumerLagMilestone]) -> list[AdaptiveReplayMetric]:
    out: list[AdaptiveReplayMetric] = []
    for item in items:
        derived = new_adaptive_replay_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_adaptive_replay_metric(item: AdaptiveReplayMetric) -> str:
    return classify_consumer_lag_milestone(item.measured_value())
