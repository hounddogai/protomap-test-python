"""Pending export profiles: the record, its calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingExportProfileStatus(StrEnum):
    """Where a pending export profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingExportProfile:
    """The record of a pending export profile and its current status."""

    code: str
    label: str
    ends_at: int
    active: bool
    name: str
    quantity: int
    visible: bool
    status: PendingExportProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExportProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingExportProfileStatus) -> bool:
        match self.status:
            case PendingExportProfileStatus.DRAFT:
                return next_ == PendingExportProfileStatus.PENDING
            case PendingExportProfileStatus.PENDING:
                match next_:
                    case PendingExportProfileStatus.CLOSED:
                        return True
                return False
            case PendingExportProfileStatus.ACTIVE:
                match next_:
                    case PendingExportProfileStatus.CLOSED:
                        return True
                return False
            case PendingExportProfileStatus.SUSPENDED:
                match next_:
                    case PendingExportProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingExportProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending export profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'pending export profile'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.quantity) * float(self.ends_at), 2)

    def copy(self) -> PendingExportProfile:
        return PendingExportProfile(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            active=self.active,
            name=self.name,
            quantity=self.quantity,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_export_profile(code: str, label: str) -> PendingExportProfile:
    """Starts a pending export profile in status draft."""
    return PendingExportProfile(
        code=code,
        label=label,
        ends_at=0,
        active=False,
        name="",
        quantity=0,
        visible=False,
        status=PendingExportProfileStatus.DRAFT,
    )


class PendingExportProfileStep(Protocol):
    """One step of the pending export profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingExportProfile, value: float) -> float: ...


@dataclass
class PercentPendingExportProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingExportProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelPendingExportProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingExportProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPendingExportProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingExportProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingExportProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingExportProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPendingExportProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingExportProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingExportProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingExportProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingExportProfileEngine:
    """Runs the pending export profile steps in order and keeps a trace of each."""

    steps: list[PendingExportProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingExportProfile) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[PendingExportProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_export_profile_engine() -> PendingExportProfileEngine:
    return PendingExportProfileEngine(
        steps=[PercentPendingExportProfileAdjuster(percent=23.0), LabelPendingExportProfileAdjuster(factors={"retail": 0.93, "east": 1.08}), CapPendingExportProfileAdjuster(cap=41023.0), RoundingPendingExportProfileAdjuster(step=0.05), MinimumPendingExportProfileAdjuster(minimum=45.5), TieredPendingExportProfileAdjuster(bounds=[4761.0, 6010.0, 8563.0, 9627.0], rates=[1.04, 1.05, 1.01, 0.95])],
        trace=[],
        floor=0.7,
        ceiling=67994.2,
    )


def probe_pending_export_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-export-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_export_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68856.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68856.0:
            break
        spent += amount
        accepted += 1
    return accepted
