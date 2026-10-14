"""Weighted steward adjustments: the record, its reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedStewardAdjustmentStatus(StrEnum):
    """Where a weighted steward adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedStewardAdjustment:
    """One weighted steward adjustment, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    version: int
    amount: float
    visible: bool
    floor_value: float
    pinned: bool
    dataset_id: str
    weight: float
    status: WeightedStewardAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedStewardAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedStewardAdjustmentStatus) -> bool:
        match self.status:
            case WeightedStewardAdjustmentStatus.CREATED:
                return next_ == WeightedStewardAdjustmentStatus.VALIDATED or next_ == WeightedStewardAdjustmentStatus.RETIRED
            case WeightedStewardAdjustmentStatus.VALIDATED:
                return next_ == WeightedStewardAdjustmentStatus.PUBLISHED or next_ == WeightedStewardAdjustmentStatus.RETIRED
            case WeightedStewardAdjustmentStatus.PUBLISHED:
                match next_:
                    case WeightedStewardAdjustmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedStewardAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted steward adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'weighted steward adjustment'} {self.code}"

    def projected_load(self) -> float:
        return round(self.weight - float(self.grace_days), 2)

    def copy(self) -> WeightedStewardAdjustment:
        return WeightedStewardAdjustment(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            version=self.version,
            amount=self.amount,
            visible=self.visible,
            floor_value=self.floor_value,
            pinned=self.pinned,
            dataset_id=self.dataset_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_steward_adjustment(code: str, label: str) -> WeightedStewardAdjustment:
    """Starts a weighted steward adjustment in status created."""
    return WeightedStewardAdjustment(
        code=code,
        label=label,
        grace_days=0,
        version=0,
        amount=0.0,
        visible=False,
        floor_value=0.0,
        pinned=False,
        dataset_id="",
        weight=0.0,
        status=WeightedStewardAdjustmentStatus.CREATED,
    )


@dataclass
class WeightedStewardAdjustmentReport:
    """Totals of weighted steward adjustments by label."""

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


def build_weighted_steward_adjustment_report(
    title: str,
    items: list[WeightedStewardAdjustment],
    clock: Clock,
) -> WeightedStewardAdjustmentReport:
    groups: dict[str, list[WeightedStewardAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedStewardAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return WeightedStewardAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_steward_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-steward-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_steward_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_steward_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
