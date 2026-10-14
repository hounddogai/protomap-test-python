"""Manual sync run groups: the record, its calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualSyncRunGroupStatus(StrEnum):
    """Where a manual sync run group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualSyncRunGroup:
    """A manual sync run group. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    active: bool
    label: str
    source: str
    margin: float
    cost: float
    starts_at: int
    created_at: int
    status: ManualSyncRunGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSyncRunGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualSyncRunGroupStatus) -> bool:
        match self.status:
            case ManualSyncRunGroupStatus.PROPOSED:
                return next_ == ManualSyncRunGroupStatus.APPROVED or next_ == ManualSyncRunGroupStatus.WITHDRAWN
            case ManualSyncRunGroupStatus.APPROVED:
                match next_:
                    case ManualSyncRunGroupStatus.REJECTED | ManualSyncRunGroupStatus.WITHDRAWN:
                        return True
                return False
            case ManualSyncRunGroupStatus.REJECTED:
                return next_ == ManualSyncRunGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualSyncRunGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual sync run group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.starts_at) * self.margin, 2)

    def copy(self) -> ManualSyncRunGroup:
        return ManualSyncRunGroup(
            code=self.code,
            name=self.name,
            description=self.description,
            active=self.active,
            label=self.label,
            source=self.source,
            margin=self.margin,
            cost=self.cost,
            starts_at=self.starts_at,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_sync_run_group(code: str, name: str) -> ManualSyncRunGroup:
    """Starts a manual sync run group in status proposed."""
    return ManualSyncRunGroup(
        code=code,
        name=name,
        description="",
        active=False,
        label="",
        source="",
        margin=0.0,
        cost=0.0,
        starts_at=0,
        created_at=0,
        status=ManualSyncRunGroupStatus.PROPOSED,
    )


class ManualSyncRunGroupAdjuster(Protocol):
    """One step of the manual sync run group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualSyncRunGroup, value: float) -> float: ...


@dataclass
class CapManualSyncRunGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualSyncRunGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualSyncRunGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualSyncRunGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualSyncRunGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualSyncRunGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualSyncRunGroupCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ManualSyncRunGroup, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentManualSyncRunGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualSyncRunGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualSyncRunGroupEngine:
    """Runs the manual sync run group steps in order and keeps a trace of each."""

    steps: list[ManualSyncRunGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualSyncRunGroup) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualSyncRunGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_sync_run_group_engine(flags: Registry) -> ManualSyncRunGroupEngine:
    return ManualSyncRunGroupEngine(
        steps=[CapManualSyncRunGroupAdjuster(cap=46757.0), FlaggedManualSyncRunGroupAdjuster(flags=flags, flag="manual-sync-run-group-batched", percent=2.8), TieredManualSyncRunGroupAdjuster(bounds=[34.0, 1422.0, 2056.0, 3998.0], rates=[1.12, 0.83, 0.85, 1.13]), ManualSyncRunGroupCreatedAtOffsetAdjuster(weight=0.96), PercentManualSyncRunGroupAdjuster(percent=8.4)],
        trace=[],
        floor=0.1,
        ceiling=50920.4,
    )


@dataclass
class ManualSyncRunGroupReport:
    """Totals of manual sync run groups by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_manual_sync_run_group_report(
    title: str,
    items: list[ManualSyncRunGroup],
    clock: Clock,
) -> ManualSyncRunGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualSyncRunGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_sync_run_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_manual_sync_run_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-sync-run-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_sync_run_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_sync_run_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
