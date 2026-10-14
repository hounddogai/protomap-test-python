"""Batched chargeback checkpoints: the record, its calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.credit_schedule.manual_warehouse_credit_schedule import (
    ManualWarehouseCreditSchedule,
    classify_manual_warehouse_credit_schedule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedChargebackCheckpointStatus(StrEnum):
    """Where a batched chargeback checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedChargebackCheckpoint:
    """A batched chargeback checkpoint as the chargeback team keeps it."""

    code: str
    name: str
    source: str
    sequence: int
    ceiling: float
    title: str
    region: str
    tags: list[str]
    watermark: int
    status: BatchedChargebackCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedChargebackCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedChargebackCheckpointStatus) -> bool:
        match self.status:
            case BatchedChargebackCheckpointStatus.CREATED:
                return next_ == BatchedChargebackCheckpointStatus.PUBLISHED or next_ == BatchedChargebackCheckpointStatus.RETIRED
            case BatchedChargebackCheckpointStatus.VALIDATED:
                match next_:
                    case BatchedChargebackCheckpointStatus.PUBLISHED | BatchedChargebackCheckpointStatus.RETIRED:
                        return True
                return False
            case BatchedChargebackCheckpointStatus.PUBLISHED:
                return next_ == BatchedChargebackCheckpointStatus.RETIRED
        return False

    def move_to(self, next_: BatchedChargebackCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched chargeback checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.watermark) - float(self.sequence), 2)

    def copy(self) -> BatchedChargebackCheckpoint:
        return BatchedChargebackCheckpoint(
            code=self.code,
            name=self.name,
            source=self.source,
            sequence=self.sequence,
            ceiling=self.ceiling,
            title=self.title,
            region=self.region,
            tags=self.tags,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_chargeback_checkpoint(code: str, name: str) -> BatchedChargebackCheckpoint:
    """Starts a batched chargeback checkpoint in status created."""
    return BatchedChargebackCheckpoint(
        code=code,
        name=name,
        source="",
        sequence=0,
        ceiling=0.0,
        title="",
        region="",
        tags=[],
        watermark=0,
        status=BatchedChargebackCheckpointStatus.CREATED,
    )


class BatchedChargebackCheckpointStep(Protocol):
    """One step of the batched chargeback checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedChargebackCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedBatchedChargebackCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedChargebackCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedChargebackCheckpointSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: BatchedChargebackCheckpoint, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class RoundingBatchedChargebackCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedChargebackCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedChargebackCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedChargebackCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedChargebackCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedChargebackCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedChargebackCheckpointEngine:
    """Runs the batched chargeback checkpoint steps in order and keeps a trace of each."""

    steps: list[BatchedChargebackCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedChargebackCheckpoint) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedChargebackCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_chargeback_checkpoint_engine(flags: Registry) -> BatchedChargebackCheckpointEngine:
    return BatchedChargebackCheckpointEngine(
        steps=[FlaggedBatchedChargebackCheckpointAdjuster(flags=flags, flag="batched-chargeback-checkpoint-capped", percent=-7.6), BatchedChargebackCheckpointSequenceOffsetAdjuster(weight=1.83), RoundingBatchedChargebackCheckpointAdjuster(step=0.5), MinimumBatchedChargebackCheckpointAdjuster(minimum=13.3), TieredBatchedChargebackCheckpointAdjuster(bounds=[106.0, 296.0, 824.0], rates=[0.93, 1.04, 1.12])],
        trace=[],
        floor=4.5,
        ceiling=53974.7,
    )


@dataclass
class BatchedChargebackCheckpointView:
    """How screens and exports show a batched chargeback checkpoint."""

    code: str
    name_text: str
    source: str
    sequence: str
    ceiling: str
    title: str
    region: str
    watermark_text: str
    status_label: str


def to_batched_chargeback_checkpoint_view(item: BatchedChargebackCheckpoint) -> BatchedChargebackCheckpointView:
    return BatchedChargebackCheckpointView(
        code=item.code,
        name_text=item.name,
        source=item.source,
        sequence=str(item.sequence),
        ceiling=format(item.ceiling, ".2f"),
        title=item.title,
        region=truncate(item.region, 40),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_batched_chargeback_checkpoint_views(
    items: list[BatchedChargebackCheckpoint],
) -> list[BatchedChargebackCheckpointView]:
    views: list[BatchedChargebackCheckpointView] = []
    for item in items:
        views.append(to_batched_chargeback_checkpoint_view(item))
    return views


def sum_batched_chargeback_checkpoint_view(view: BatchedChargebackCheckpointView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_ceiling = float(view.ceiling)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_sequence) + parsed_ceiling + float(parsed_watermark)


@dataclass
class BatchedChargebackCheckpointReport:
    """Totals of batched chargeback checkpoints by source."""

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


def build_batched_chargeback_checkpoint_report(
    title: str,
    items: list[BatchedChargebackCheckpoint],
    clock: Clock,
) -> BatchedChargebackCheckpointReport:
    groups: dict[str, list[BatchedChargebackCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedChargebackCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return BatchedChargebackCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_chargeback_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90641.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90641.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_chargeback_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_chargeback_checkpoint_code(code: str) -> str:
    """Puts a batched chargeback checkpoint code in its canonical BCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCC-"):
        return clean
    return f"BCC-{clean.replace(' ', '-')}"


def summarize_manual_warehouse_credit_schedules_for_checkpoint(
    items: list[ManualWarehouseCreditSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_batched_chargeback_checkpoints_from_schedule(
    items: list[ManualWarehouseCreditSchedule],
) -> list[BatchedChargebackCheckpoint]:
    out: list[BatchedChargebackCheckpoint] = []
    for item in items:
        derived = new_batched_chargeback_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_batched_chargeback_checkpoint(item: BatchedChargebackCheckpoint) -> str:
    return classify_manual_warehouse_credit_schedule(item.effective_total())
