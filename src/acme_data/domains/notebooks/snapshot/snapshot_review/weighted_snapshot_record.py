"""Weighted snapshot records: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class WeightedSnapshotRecordStatus(StrEnum):
    """Where a weighted snapshot record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedSnapshotRecord:
    """A weighted snapshot record as the snapshot team keeps it."""

    code: str
    name: str
    unit: str
    batch_size: int
    floor_value: float
    rate: float
    starts_at: int
    revision: int
    checksum: str
    label: str
    timezone: str
    status: WeightedSnapshotRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedSnapshotRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedSnapshotRecordStatus) -> bool:
        match self.status:
            case WeightedSnapshotRecordStatus.REQUESTED:
                return next_ == WeightedSnapshotRecordStatus.GRANTED or next_ == WeightedSnapshotRecordStatus.REVOKED
            case WeightedSnapshotRecordStatus.GRANTED:
                match next_:
                    case WeightedSnapshotRecordStatus.REVOKED | WeightedSnapshotRecordStatus.EXPIRED:
                        return True
                return False
            case WeightedSnapshotRecordStatus.REVOKED:
                return next_ == WeightedSnapshotRecordStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedSnapshotRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted snapshot record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'weighted snapshot record'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.revision) * float(self.batch_size), 2)

    def copy(self) -> WeightedSnapshotRecord:
        return WeightedSnapshotRecord(
            code=self.code,
            name=self.name,
            unit=self.unit,
            batch_size=self.batch_size,
            floor_value=self.floor_value,
            rate=self.rate,
            starts_at=self.starts_at,
            revision=self.revision,
            checksum=self.checksum,
            label=self.label,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_snapshot_record(code: str, name: str) -> WeightedSnapshotRecord:
    """Starts a weighted snapshot record in status requested."""
    return WeightedSnapshotRecord(
        code=code,
        name=name,
        unit="",
        batch_size=0,
        floor_value=0.0,
        rate=0.0,
        starts_at=0,
        revision=0,
        checksum="",
        label="",
        timezone="",
        status=WeightedSnapshotRecordStatus.REQUESTED,
    )


class WeightedSnapshotRecordStep(Protocol):
    """One step of the weighted snapshot record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedSnapshotRecord, value: float) -> float: ...


@dataclass
class UnitWeightedSnapshotRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedSnapshotRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedSnapshotRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedSnapshotRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedSnapshotRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedSnapshotRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedSnapshotRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedSnapshotRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedSnapshotRecordEngine:
    """Runs the weighted snapshot record steps in order and keeps a trace of each."""

    steps: list[WeightedSnapshotRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedSnapshotRecord) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedSnapshotRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_snapshot_record_engine(flags: Registry) -> WeightedSnapshotRecordEngine:
    return WeightedSnapshotRecordEngine(
        steps=[UnitWeightedSnapshotRecordAdjuster(factors={"online": 1.1}), TieredWeightedSnapshotRecordAdjuster(bounds=[5689.0, 6017.0], rates=[1.18, 0.95]), CapWeightedSnapshotRecordAdjuster(cap=12244.0), FlaggedWeightedSnapshotRecordAdjuster(flags=flags, flag="weighted-snapshot-record-primary", percent=9.8)],
        trace=[],
        floor=4.0,
        ceiling=51820.4,
    )


@dataclass
class WeightedSnapshotRecordView:
    """How screens and exports show a weighted snapshot record."""

    code: str
    name: str
    unit: str
    batch_size: str
    floor_value: str
    rate: str
    starts_at: str
    revision_text: str
    checksum: str
    label: str
    timezone: str
    status_label: str


def to_weighted_snapshot_record_view(item: WeightedSnapshotRecord) -> WeightedSnapshotRecordView:
    return WeightedSnapshotRecordView(
        code=truncate(item.code, 120),
        name=item.name,
        unit=item.unit,
        batch_size=str(item.batch_size),
        floor_value=format(item.floor_value, ".2f"),
        rate=format(item.rate, ".2f"),
        starts_at=str(item.starts_at),
        revision_text=str(item.revision),
        checksum=item.checksum,
        label=item.label,
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_snapshot_record_views(items: list[WeightedSnapshotRecord]) -> list[WeightedSnapshotRecordView]:
    views: list[WeightedSnapshotRecordView] = []
    for item in items:
        views.append(to_weighted_snapshot_record_view(item))
    return views


def sum_weighted_snapshot_record_view(view: WeightedSnapshotRecordView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_floor_value = float(view.floor_value)
    parsed_rate = float(view.rate)
    return float(parsed_batch_size) + parsed_floor_value + parsed_rate


def classify_weighted_snapshot_record(score: float) -> str:
    """Names the band a weighted snapshot record score falls in."""
    if score < 13.3:
        return "elevated"
    if score < 16.1:
        return "critical"
    if score < 40.3:
        return "ok"
    if score < 80.8:
        return "medium"
    return "high"


def weighted_snapshot_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
