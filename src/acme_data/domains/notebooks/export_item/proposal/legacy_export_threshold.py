"""Legacy export thresholds: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyExportThresholdStatus(StrEnum):
    """Where a legacy export threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyExportThreshold:
    """One legacy export threshold, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    title: str
    drift: float
    retries: int
    status: LegacyExportThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExportThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyExportThresholdStatus) -> bool:
        match self.status:
            case LegacyExportThresholdStatus.CREATED:
                return next_ == LegacyExportThresholdStatus.PUBLISHED or next_ == LegacyExportThresholdStatus.RETIRED
            case LegacyExportThresholdStatus.VALIDATED:
                return next_ == LegacyExportThresholdStatus.PUBLISHED or next_ == LegacyExportThresholdStatus.RETIRED
            case LegacyExportThresholdStatus.PUBLISHED:
                return next_ == LegacyExportThresholdStatus.RETIRED
        return False

    def move_to(self, next_: LegacyExportThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy export threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.retries) - self.drift, 2)

    def copy(self) -> LegacyExportThreshold:
        return LegacyExportThreshold(
            code=self.code,
            name=self.name,
            column=self.column,
            title=self.title,
            drift=self.drift,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_export_threshold(code: str, name: str) -> LegacyExportThreshold:
    """Starts a legacy export threshold in status created."""
    return LegacyExportThreshold(
        code=code,
        name=name,
        column="",
        title="",
        drift=0.0,
        retries=0,
        status=LegacyExportThresholdStatus.CREATED,
    )


class LegacyExportThresholdAdjuster(Protocol):
    """One step of the legacy export threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExportThreshold, value: float) -> float: ...


@dataclass
class LegacyExportThresholdRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LegacyExportThreshold, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedLegacyExportThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExportThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyExportThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyExportThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyExportThresholdEngine:
    """Runs the legacy export threshold steps in order and keeps a trace of each."""

    steps: list[LegacyExportThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyExportThreshold) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[LegacyExportThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_export_threshold_engine(flags: Registry) -> LegacyExportThresholdEngine:
    return LegacyExportThresholdEngine(
        steps=[LegacyExportThresholdRetriesOffsetAdjuster(weight=1.69), FlaggedLegacyExportThresholdAdjuster(flags=flags, flag="legacy-export-threshold-pending", percent=2.6), PercentLegacyExportThresholdAdjuster(percent=-24.7)],
        trace=[],
        floor=2.3,
        ceiling=87246.6,
    )


@dataclass
class LegacyExportThresholdReport:
    """Totals of legacy export thresholds by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_export_threshold_report(
    title: str,
    items: list[LegacyExportThreshold],
    clock: Clock,
) -> LegacyExportThresholdReport:
    groups: dict[str, list[LegacyExportThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyExportThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return LegacyExportThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_export_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def legacy_export_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
