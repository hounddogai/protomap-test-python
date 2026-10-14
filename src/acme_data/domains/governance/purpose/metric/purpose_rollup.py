"""Purpose rollups: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PurposeRollupStatus(StrEnum):
    """Where a purpose rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PurposeRollup:
    """The record of a purpose rollup and its current status."""

    code: str
    title: str
    owner_id: str
    priority: int
    partition: str
    bytes_scanned: int
    description: str
    unit: str
    freshness_hours: int
    timezone: str
    reviewer: str
    status: PurposeRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeRollupStatus) -> bool:
        match self.status:
            case PurposeRollupStatus.CREATED:
                match next_:
                    case PurposeRollupStatus.RETIRED:
                        return True
                return False
            case PurposeRollupStatus.VALIDATED:
                return next_ == PurposeRollupStatus.PUBLISHED or next_ == PurposeRollupStatus.RETIRED
            case PurposeRollupStatus.PUBLISHED:
                match next_:
                    case PurposeRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.priority) + float(self.freshness_hours), 2)

    def copy(self) -> PurposeRollup:
        return PurposeRollup(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            priority=self.priority,
            partition=self.partition,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            unit=self.unit,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_purpose_rollup(code: str, title: str) -> PurposeRollup:
    """Starts a purpose rollup in status created."""
    return PurposeRollup(
        code=code,
        title=title,
        owner_id="",
        priority=0,
        partition="",
        bytes_scanned=0,
        description="",
        unit="",
        freshness_hours=0,
        timezone="",
        reviewer="",
        status=PurposeRollupStatus.CREATED,
    )


class PurposeRollupStep(Protocol):
    """One step of the purpose rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeRollup, value: float) -> float: ...


@dataclass
class PercentPurposeRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPurposeRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPurposeRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeRollupEngine:
    """Runs the purpose rollup steps in order and keeps a trace of each."""

    steps: list[PurposeRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeRollup) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_rollup_engine(flags: Registry) -> PurposeRollupEngine:
    return PurposeRollupEngine(
        steps=[PercentPurposeRollupAdjuster(percent=-19.4), CapPurposeRollupAdjuster(cap=28291.0), FlaggedPurposeRollupAdjuster(flags=flags, flag="purpose-rollup-pending", percent=6.3)],
        trace=[],
        floor=3.4,
        ceiling=13557.6,
    )


def purpose_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_purpose_rollup_code(code: str) -> str:
    """Puts a purpose rollup code in its canonical PR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PR-"):
        return clean
    return f"PR-{clean.replace(' ', '-')}"


def purpose_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_purpose_rollup(score: float) -> str:
    """Names the band a purpose rollup score falls in."""
    if score < 20.1:
        return "elevated"
    if score < 99.4:
        return "ok"
    return "medium"
