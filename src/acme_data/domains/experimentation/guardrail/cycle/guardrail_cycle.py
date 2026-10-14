"""Guardrail cycles: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class GuardrailCycleStatus(StrEnum):
    """Where a guardrail cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GuardrailCycle:
    """A guardrail cycle as the guardrail team keeps it."""

    code: str
    label: str
    ratio: float
    cost: float
    amount: float
    threshold: float
    drift: float
    floor_value: float
    status: GuardrailCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GuardrailCycleStatus) -> bool:
        match self.status:
            case GuardrailCycleStatus.NEW:
                match next_:
                    case GuardrailCycleStatus.RUNNING | GuardrailCycleStatus.FAILED:
                        return True
                return False
            case GuardrailCycleStatus.QUEUED:
                match next_:
                    case GuardrailCycleStatus.DONE | GuardrailCycleStatus.FAILED:
                        return True
                return False
            case GuardrailCycleStatus.RUNNING:
                return next_ == GuardrailCycleStatus.FAILED
            case GuardrailCycleStatus.DONE:
                match next_:
                    case GuardrailCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(self.cost + self.drift, 2)

    def copy(self) -> GuardrailCycle:
        return GuardrailCycle(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            cost=self.cost,
            amount=self.amount,
            threshold=self.threshold,
            drift=self.drift,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_guardrail_cycle(code: str, label: str) -> GuardrailCycle:
    """Starts a guardrail cycle in status new."""
    return GuardrailCycle(
        code=code,
        label=label,
        ratio=0.0,
        cost=0.0,
        amount=0.0,
        threshold=0.0,
        drift=0.0,
        floor_value=0.0,
        status=GuardrailCycleStatus.NEW,
    )


class GuardrailCycleAdjuster(Protocol):
    """One step of the guardrail cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailCycle, value: float) -> float: ...


@dataclass
class LabelGuardrailCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GuardrailCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGuardrailCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGuardrailCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGuardrailCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGuardrailCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGuardrailCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GuardrailCycleEngine:
    """Runs the guardrail cycle steps in order and keeps a trace of each."""

    steps: list[GuardrailCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GuardrailCycle) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[GuardrailCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_guardrail_cycle_engine(flags: Registry) -> GuardrailCycleEngine:
    return GuardrailCycleEngine(
        steps=[LabelGuardrailCycleAdjuster(factors={"south": 1.08, "north": 1.04}), RoundingGuardrailCycleAdjuster(step=0.1), FlaggedGuardrailCycleAdjuster(flags=flags, flag="guardrail-cycle-pending", percent=-1.7), CapGuardrailCycleAdjuster(cap=41298.0), TieredGuardrailCycleAdjuster(bounds=[2920.0, 3956.0, 6867.0], rates=[0.85, 0.98, 1.02]), MinimumGuardrailCycleAdjuster(minimum=26.8)],
        trace=[],
        floor=4.4,
        ceiling=41369.1,
    )


def classify_guardrail_cycle(score: float) -> str:
    """Names the band a guardrail cycle score falls in."""
    if score < 15.6:
        return "critical"
    if score < 26.3:
        return "low"
    return "medium"


def guardrail_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10539.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10539.0:
            break
        spent += amount
        accepted += 1
    return accepted


def guardrail_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def guardrail_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
