"""Rolling sync run slots: the record, its calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingSyncRunSlotStatus(StrEnum):
    """Where a rolling sync run slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingSyncRunSlot:
    """A rolling sync run slot as the sync run team keeps it."""

    code: str
    title: str
    duration_minutes: int
    pinned: bool
    ends_at: int
    owner_team: str
    status: RollingSyncRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSyncRunSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingSyncRunSlotStatus) -> bool:
        match self.status:
            case RollingSyncRunSlotStatus.PROPOSED:
                return next_ == RollingSyncRunSlotStatus.REJECTED
            case RollingSyncRunSlotStatus.APPROVED:
                match next_:
                    case RollingSyncRunSlotStatus.REJECTED | RollingSyncRunSlotStatus.WITHDRAWN:
                        return True
                return False
            case RollingSyncRunSlotStatus.REJECTED:
                return next_ == RollingSyncRunSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingSyncRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling sync run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) - float(self.ends_at), 2)

    def copy(self) -> RollingSyncRunSlot:
        return RollingSyncRunSlot(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            pinned=self.pinned,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_sync_run_slot(code: str, title: str) -> RollingSyncRunSlot:
    """Starts a rolling sync run slot in status proposed."""
    return RollingSyncRunSlot(
        code=code,
        title=title,
        duration_minutes=0,
        pinned=False,
        ends_at=0,
        owner_team="",
        status=RollingSyncRunSlotStatus.PROPOSED,
    )


class RollingSyncRunSlotFactor(Protocol):
    """One step of the rolling sync run slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSyncRunSlot, value: float) -> float: ...


@dataclass
class OwnerTeamRollingSyncRunSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RollingSyncRunSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRollingSyncRunSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingSyncRunSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingSyncRunSlotDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: RollingSyncRunSlot, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class PercentRollingSyncRunSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingSyncRunSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingSyncRunSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingSyncRunSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingSyncRunSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingSyncRunSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingSyncRunSlotEngine:
    """Runs the rolling sync run slot steps in order and keeps a trace of each."""

    steps: list[RollingSyncRunSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingSyncRunSlot) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[RollingSyncRunSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_sync_run_slot_engine() -> RollingSyncRunSlotEngine:
    return RollingSyncRunSlotEngine(
        steps=[OwnerTeamRollingSyncRunSlotAdjuster(factors={"north": 0.92, "south": 1.23, "west": 1.02}), MinimumRollingSyncRunSlotAdjuster(minimum=18.2), RollingSyncRunSlotDurationMinutesOffsetAdjuster(weight=1.34), PercentRollingSyncRunSlotAdjuster(percent=2.3), RoundingRollingSyncRunSlotAdjuster(step=1.0), CapRollingSyncRunSlotAdjuster(cap=11606.0)],
        trace=[],
        floor=3.2,
        ceiling=33688.3,
    )


@dataclass
class RollingSyncRunSlotReport:
    """Totals of rolling sync run slots by owner team."""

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


def build_rolling_sync_run_slot_report(
    title: str,
    items: list[RollingSyncRunSlot],
    clock: Clock,
) -> RollingSyncRunSlotReport:
    groups: dict[str, list[RollingSyncRunSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingSyncRunSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RollingSyncRunSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_sync_run_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13784.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13784.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_sync_run_slot_code(code: str) -> str:
    """Puts a rolling sync run slot code in its canonical RSRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRS-"):
        return clean
    return f"RSRS-{clean.replace(' ', '-')}"
