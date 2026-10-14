"""Idle cluster targets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class IdleClusterTargetStatus(StrEnum):
    """Where a idle cluster target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterTarget:
    """A idle cluster target as the idle cluster team keeps it."""

    code: str
    title: str
    drift: float
    quantity: int
    limit: int
    budget: float
    floor_value: float
    status: IdleClusterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterTargetStatus) -> bool:
        match self.status:
            case IdleClusterTargetStatus.OPEN:
                return next_ == IdleClusterTargetStatus.RESOLVED
            case IdleClusterTargetStatus.IN_REVIEW:
                return next_ == IdleClusterTargetStatus.RESOLVED or next_ == IdleClusterTargetStatus.ARCHIVED
            case IdleClusterTargetStatus.RESOLVED:
                return next_ == IdleClusterTargetStatus.REOPENED or next_ == IdleClusterTargetStatus.ARCHIVED
            case IdleClusterTargetStatus.REOPENED:
                return next_ == IdleClusterTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: IdleClusterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.floor_value * self.drift, 2)

    def copy(self) -> IdleClusterTarget:
        return IdleClusterTarget(
            code=self.code,
            title=self.title,
            drift=self.drift,
            quantity=self.quantity,
            limit=self.limit,
            budget=self.budget,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_idle_cluster_target(code: str, title: str) -> IdleClusterTarget:
    """Starts a idle cluster target in status open."""
    return IdleClusterTarget(
        code=code,
        title=title,
        drift=0.0,
        quantity=0,
        limit=0,
        budget=0.0,
        floor_value=0.0,
        status=IdleClusterTargetStatus.OPEN,
    )


class IdleClusterTargetRule(Protocol):
    """A rule a idle cluster target must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterTarget) -> list[str]: ...


@dataclass
class IdleClusterTargetBudgetRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterTarget) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterTargetCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterTargetRequiredTitleRule:
    message: str

    def check(self, item: IdleClusterTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterTargetValidator:
    """Runs every rule of a idle cluster target."""

    rules: list[IdleClusterTargetRule]

    def validate(self, item: IdleClusterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_target_validator() -> IdleClusterTargetValidator:
    return IdleClusterTargetValidator(
        rules=[IdleClusterTargetBudgetRangeRule(min=0.8, max=1611.4), IdleClusterTargetCodePrefixRule(prefix="ACM"), IdleClusterTargetRequiredTitleRule(message="idle cluster target needs an entry")],
    )


class IdleClusterTargetStep(Protocol):
    """One step of the idle cluster target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterTarget, value: float) -> float: ...


@dataclass
class IdleClusterTargetQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: IdleClusterTarget, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PercentIdleClusterTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedIdleClusterTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IdleClusterTargetEngine:
    """Runs the idle cluster target steps in order and keeps a trace of each."""

    steps: list[IdleClusterTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IdleClusterTarget) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[IdleClusterTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_idle_cluster_target_engine(flags: Registry) -> IdleClusterTargetEngine:
    return IdleClusterTargetEngine(
        steps=[IdleClusterTargetQuantityOffsetAdjuster(weight=0.64), PercentIdleClusterTargetAdjuster(percent=16.8), FlaggedIdleClusterTargetAdjuster(flags=flags, flag="idle-cluster-target-fallback", percent=-4.8)],
        trace=[],
        floor=3.6,
        ceiling=57202.4,
    )


@dataclass
class IdleClusterTargetView:
    """How screens and exports show a idle cluster target."""

    code: str
    title: str
    drift: str
    quantity: str
    limit: str
    budget_text: str
    floor_value_text: str
    status_label: str


def to_idle_cluster_target_view(item: IdleClusterTarget) -> IdleClusterTargetView:
    return IdleClusterTargetView(
        code=item.code,
        title=item.title,
        drift=format(item.drift, ".2f"),
        quantity=str(item.quantity),
        limit=str(item.limit),
        budget_text=format(item.budget, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_target_views(items: list[IdleClusterTarget]) -> list[IdleClusterTargetView]:
    views: list[IdleClusterTargetView] = []
    for item in items:
        views.append(to_idle_cluster_target_view(item))
    return views


def sum_idle_cluster_target_view(view: IdleClusterTargetView) -> float:
    parsed_drift = float(view.drift)
    parsed_quantity = int(view.quantity)
    parsed_limit = int(view.limit)
    return parsed_drift + float(parsed_quantity) + float(parsed_limit)


def classify_idle_cluster_target(score: float) -> str:
    """Names the band a idle cluster target score falls in."""
    if score < 6.1:
        return "minimal"
    if score < 27.7:
        return "low"
    if score < 39.4:
        return "critical"
    if score < 97.5:
        return "high"
    return "elevated"


def normalize_idle_cluster_target_code(code: str) -> str:
    """Puts a idle cluster target code in its canonical ICT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICT-"):
        return clean
    return f"ICT-{clean.replace(' ', '-')}"


def idle_cluster_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9638.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9638.0:
            break
        spent += amount
        accepted += 1
    return accepted
