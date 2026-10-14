"""Pending query plan scores: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PendingQueryPlanScoreStatus(StrEnum):
    """Where a pending query plan score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingQueryPlanScore:
    """A pending query plan score. Its code is unique within a tenant."""

    code: str
    label: str
    threshold: float
    minimum: float
    currency: str
    attributes: dict[str, str]
    batch_size: int
    status: PendingQueryPlanScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanScoreStatus) -> bool:
        match self.status:
            case PendingQueryPlanScoreStatus.IDLE:
                return next_ == PendingQueryPlanScoreStatus.DRAINING
            case PendingQueryPlanScoreStatus.WARMING:
                match next_:
                    case PendingQueryPlanScoreStatus.READY | PendingQueryPlanScoreStatus.DRAINING:
                        return True
                return False
            case PendingQueryPlanScoreStatus.READY:
                match next_:
                    case PendingQueryPlanScoreStatus.DRAINING | PendingQueryPlanScoreStatus.STOPPED:
                        return True
                return False
            case PendingQueryPlanScoreStatus.DRAINING:
                return next_ == PendingQueryPlanScoreStatus.STOPPED
        return False

    def move_to(self, next_: PendingQueryPlanScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.minimum + self.threshold, 2)

    def copy(self) -> PendingQueryPlanScore:
        return PendingQueryPlanScore(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            minimum=self.minimum,
            currency=self.currency,
            attributes=self.attributes,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_query_plan_score(code: str, label: str) -> PendingQueryPlanScore:
    """Starts a pending query plan score in status idle."""
    return PendingQueryPlanScore(
        code=code,
        label=label,
        threshold=0.0,
        minimum=0.0,
        currency="",
        attributes={},
        batch_size=0,
        status=PendingQueryPlanScoreStatus.IDLE,
    )


class PendingQueryPlanScoreFactor(Protocol):
    """One step of the pending query plan score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryPlanScore, value: float) -> float: ...


@dataclass
class MinimumPendingQueryPlanScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQueryPlanScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPendingQueryPlanScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingQueryPlanScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingQueryPlanScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingQueryPlanScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingQueryPlanScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingQueryPlanScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelPendingQueryPlanScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingQueryPlanScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingQueryPlanScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingQueryPlanScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingQueryPlanScoreEngine:
    """Runs the pending query plan score steps in order and keeps a trace of each."""

    steps: list[PendingQueryPlanScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingQueryPlanScore) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[PendingQueryPlanScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_query_plan_score_engine(flags: Registry) -> PendingQueryPlanScoreEngine:
    return PendingQueryPlanScoreEngine(
        steps=[MinimumPendingQueryPlanScoreAdjuster(minimum=0.5), CapPendingQueryPlanScoreAdjuster(cap=46705.0), FlaggedPendingQueryPlanScoreAdjuster(flags=flags, flag="pending-query-plan-score-lenient", percent=2.9), RoundingPendingQueryPlanScoreAdjuster(step=0.5), LabelPendingQueryPlanScoreAdjuster(factors={"central": 0.94, "west": 1.02, "east": 1.29}), PercentPendingQueryPlanScoreAdjuster(percent=18.7)],
        trace=[],
        floor=1.1,
        ceiling=51549.9,
    )


@dataclass
class PendingQueryPlanScoreView:
    """How screens and exports show a pending query plan score."""

    code: str
    label: str
    threshold: str
    minimum: str
    currency_text: str
    batch_size: str
    status_label: str


def to_pending_query_plan_score_view(item: PendingQueryPlanScore) -> PendingQueryPlanScoreView:
    return PendingQueryPlanScoreView(
        code=item.code,
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        minimum=format(item.minimum, ".2f"),
        currency_text=item.currency,
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_plan_score_views(items: list[PendingQueryPlanScore]) -> list[PendingQueryPlanScoreView]:
    views: list[PendingQueryPlanScoreView] = []
    for item in items:
        views.append(to_pending_query_plan_score_view(item))
    return views


def sum_pending_query_plan_score_view(view: PendingQueryPlanScoreView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_minimum = float(view.minimum)
    parsed_batch_size = int(view.batch_size)
    return parsed_threshold + parsed_minimum + float(parsed_batch_size)


def pending_query_plan_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_query_plan_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66106.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66106.0:
            break
        spent += amount
        accepted += 1
    return accepted
