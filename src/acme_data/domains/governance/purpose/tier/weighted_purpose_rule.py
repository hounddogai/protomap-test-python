"""Weighted purpose rules: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedPurposeRuleStatus(StrEnum):
    """Where a weighted purpose rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedPurposeRule:
    """A weighted purpose rule. Its code is unique within a tenant."""

    code: str
    name: str
    owner_id: str
    batch_size: int
    capacity: int
    status: WeightedPurposeRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPurposeRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedPurposeRuleStatus) -> bool:
        match self.status:
            case WeightedPurposeRuleStatus.IDLE:
                match next_:
                    case WeightedPurposeRuleStatus.READY | WeightedPurposeRuleStatus.DRAINING:
                        return True
                return False
            case WeightedPurposeRuleStatus.WARMING:
                return next_ == WeightedPurposeRuleStatus.READY or next_ == WeightedPurposeRuleStatus.DRAINING
            case WeightedPurposeRuleStatus.READY:
                return next_ == WeightedPurposeRuleStatus.STOPPED
            case WeightedPurposeRuleStatus.DRAINING:
                match next_:
                    case WeightedPurposeRuleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedPurposeRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted purpose rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted purpose rule'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.batch_size) - float(self.capacity), 2)

    def copy(self) -> WeightedPurposeRule:
        return WeightedPurposeRule(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            batch_size=self.batch_size,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_purpose_rule(code: str, name: str) -> WeightedPurposeRule:
    """Starts a weighted purpose rule in status idle."""
    return WeightedPurposeRule(
        code=code,
        name=name,
        owner_id="",
        batch_size=0,
        capacity=0,
        status=WeightedPurposeRuleStatus.IDLE,
    )


class WeightedPurposeRuleStep(Protocol):
    """One step of the weighted purpose rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedPurposeRule, value: float) -> float: ...


@dataclass
class NameWeightedPurposeRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: WeightedPurposeRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedPurposeRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedPurposeRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedPurposeRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedPurposeRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedPurposeRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedPurposeRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedPurposeRuleCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: WeightedPurposeRule, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class CapWeightedPurposeRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedPurposeRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedPurposeRuleEngine:
    """Runs the weighted purpose rule steps in order and keeps a trace of each."""

    steps: list[WeightedPurposeRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedPurposeRule) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedPurposeRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_purpose_rule_engine(flags: Registry) -> WeightedPurposeRuleEngine:
    return WeightedPurposeRuleEngine(
        steps=[NameWeightedPurposeRuleAdjuster(factors={"east": 0.76, "retail": 1.33}), MinimumWeightedPurposeRuleAdjuster(minimum=24.1), PercentWeightedPurposeRuleAdjuster(percent=7.9), FlaggedWeightedPurposeRuleAdjuster(flags=flags, flag="weighted-purpose-rule-regional", percent=-2.9), WeightedPurposeRuleCapacityOffsetAdjuster(weight=1.68), CapWeightedPurposeRuleAdjuster(cap=39345.0)],
        trace=[],
        floor=0.5,
        ceiling=64393.2,
    )


@dataclass
class WeightedPurposeRuleView:
    """How screens and exports show a weighted purpose rule."""

    code: str
    name: str
    owner_id_text: str
    batch_size: str
    capacity: str
    status_label: str


def to_weighted_purpose_rule_view(item: WeightedPurposeRule) -> WeightedPurposeRuleView:
    return WeightedPurposeRuleView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 40),
        owner_id_text=truncate(item.owner_id, 64),
        batch_size=str(item.batch_size),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_purpose_rule_views(items: list[WeightedPurposeRule]) -> list[WeightedPurposeRuleView]:
    views: list[WeightedPurposeRuleView] = []
    for item in items:
        views.append(to_weighted_purpose_rule_view(item))
    return views


def sum_weighted_purpose_rule_view(view: WeightedPurposeRuleView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_capacity = int(view.capacity)
    return float(parsed_batch_size) + float(parsed_capacity)


def probe_weighted_purpose_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-purpose-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_purpose_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_purpose_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7954.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7954.0:
            break
        spent += amount
        accepted += 1
    return accepted
