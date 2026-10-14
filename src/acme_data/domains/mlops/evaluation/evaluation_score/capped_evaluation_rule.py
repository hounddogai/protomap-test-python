"""Capped evaluation rules: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedEvaluationRuleStatus(StrEnum):
    """Where a capped evaluation rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedEvaluationRule:
    """One capped evaluation rule, with what the planners need to act on it."""

    code: str
    label: str
    capacity: int
    weight: float
    updated_at: int
    description: str
    active: bool
    revision: int
    status: CappedEvaluationRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedEvaluationRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedEvaluationRuleStatus) -> bool:
        match self.status:
            case CappedEvaluationRuleStatus.IDLE:
                return next_ == CappedEvaluationRuleStatus.WARMING
            case CappedEvaluationRuleStatus.WARMING:
                return next_ == CappedEvaluationRuleStatus.READY or next_ == CappedEvaluationRuleStatus.STOPPED
            case CappedEvaluationRuleStatus.READY:
                return next_ == CappedEvaluationRuleStatus.DRAINING or next_ == CappedEvaluationRuleStatus.STOPPED
            case CappedEvaluationRuleStatus.DRAINING:
                match next_:
                    case CappedEvaluationRuleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedEvaluationRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped evaluation rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'capped evaluation rule'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) - self.weight, 2)

    def copy(self) -> CappedEvaluationRule:
        return CappedEvaluationRule(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            weight=self.weight,
            updated_at=self.updated_at,
            description=self.description,
            active=self.active,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_evaluation_rule(code: str, label: str) -> CappedEvaluationRule:
    """Starts a capped evaluation rule in status idle."""
    return CappedEvaluationRule(
        code=code,
        label=label,
        capacity=0,
        weight=0.0,
        updated_at=0,
        description="",
        active=False,
        revision=0,
        status=CappedEvaluationRuleStatus.IDLE,
    )


class CappedEvaluationRuleRule(Protocol):
    """A rule a capped evaluation rule must pass. Check returns its problems, or none."""

    def check(self, item: CappedEvaluationRule) -> list[str]: ...


@dataclass
class CappedEvaluationRuleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedEvaluationRule) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedEvaluationRuleCodePrefixRule:
    prefix: str

    def check(self, item: CappedEvaluationRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedEvaluationRuleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CappedEvaluationRule) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class CappedEvaluationRuleActiveGuardRule:
    limit: int

    def check(self, item: CappedEvaluationRule) -> list[str]:
        if item.active and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while active"]
        return []


@dataclass
class CappedEvaluationRuleValidator:
    """Runs every rule of a capped evaluation rule."""

    rules: list[CappedEvaluationRuleRule]

    def validate(self, item: CappedEvaluationRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedEvaluationRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedEvaluationRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_evaluation_rule_validator() -> CappedEvaluationRuleValidator:
    return CappedEvaluationRuleValidator(
        rules=[CappedEvaluationRuleUpdatedAtRangeRule(min=32, max=80), CappedEvaluationRuleCodePrefixRule(prefix="Q"), CappedEvaluationRuleCapacityRangeRule(min=64, max=255), CappedEvaluationRuleActiveGuardRule(limit=64)],
    )


@dataclass
class CappedEvaluationRuleView:
    """How screens and exports show a capped evaluation rule."""

    code_text: str
    label_text: str
    capacity: str
    weight: str
    updated_at: str
    description: str
    active_text: str
    revision: str
    status_label: str


def to_capped_evaluation_rule_view(item: CappedEvaluationRule) -> CappedEvaluationRuleView:
    return CappedEvaluationRuleView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        capacity=str(item.capacity),
        weight=format(item.weight, ".2f"),
        updated_at=str(item.updated_at),
        description=item.description,
        active_text=f"{item.active}",
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_capped_evaluation_rule_views(items: list[CappedEvaluationRule]) -> list[CappedEvaluationRuleView]:
    views: list[CappedEvaluationRuleView] = []
    for item in items:
        views.append(to_capped_evaluation_rule_view(item))
    return views


def sum_capped_evaluation_rule_view(view: CappedEvaluationRuleView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_weight = float(view.weight)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_capacity) + parsed_weight + float(parsed_updated_at)


@dataclass
class CappedEvaluationRuleReport:
    """Totals of capped evaluation rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_capped_evaluation_rule_report(
    title: str,
    items: list[CappedEvaluationRule],
    clock: Clock,
) -> CappedEvaluationRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CappedEvaluationRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_evaluation_rule(score: float) -> str:
    """Names the band a capped evaluation rule score falls in."""
    if score < 14.4:
        return "elevated"
    if score < 20.9:
        return "ok"
    if score < 47.9:
        return "high"
    if score < 50.7:
        return "medium"
    return "watch"


def probe_capped_evaluation_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-evaluation-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_evaluation_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90993.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90993.0:
            break
        spent += amount
        accepted += 1
    return accepted
