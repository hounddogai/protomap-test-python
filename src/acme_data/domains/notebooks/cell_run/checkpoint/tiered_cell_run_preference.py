"""Tiered cell run preferences: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class TieredCellRunPreferenceStatus(StrEnum):
    """Where a tiered cell run preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredCellRunPreference:
    """A tiered cell run preference. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    column: str
    threshold: float
    ratio: float
    null_ratio: float
    job_id: str
    status: TieredCellRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCellRunPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredCellRunPreferenceStatus) -> bool:
        match self.status:
            case TieredCellRunPreferenceStatus.CREATED:
                match next_:
                    case TieredCellRunPreferenceStatus.VALIDATED | TieredCellRunPreferenceStatus.RETIRED:
                        return True
                return False
            case TieredCellRunPreferenceStatus.VALIDATED:
                return next_ == TieredCellRunPreferenceStatus.PUBLISHED or next_ == TieredCellRunPreferenceStatus.RETIRED
            case TieredCellRunPreferenceStatus.PUBLISHED:
                return next_ == TieredCellRunPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: TieredCellRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cell run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) + self.threshold, 2)

    def copy(self) -> TieredCellRunPreference:
        return TieredCellRunPreference(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            column=self.column,
            threshold=self.threshold,
            ratio=self.ratio,
            null_ratio=self.null_ratio,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_cell_run_preference(code: str, title: str) -> TieredCellRunPreference:
    """Starts a tiered cell run preference in status created."""
    return TieredCellRunPreference(
        code=code,
        title=title,
        duration_minutes=0,
        column="",
        threshold=0.0,
        ratio=0.0,
        null_ratio=0.0,
        job_id="",
        status=TieredCellRunPreferenceStatus.CREATED,
    )


class TieredCellRunPreferenceFactor(Protocol):
    """One step of the tiered cell run preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCellRunPreference, value: float) -> float: ...


@dataclass
class TieredTieredCellRunPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredCellRunPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredCellRunPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCellRunPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredCellRunPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCellRunPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredCellRunPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredCellRunPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCellRunPreferenceThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: TieredCellRunPreference, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class TieredCellRunPreferenceEngine:
    """Runs the tiered cell run preference steps in order and keeps a trace of each."""

    steps: list[TieredCellRunPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredCellRunPreference) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[TieredCellRunPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_cell_run_preference_engine() -> TieredCellRunPreferenceEngine:
    return TieredCellRunPreferenceEngine(
        steps=[TieredTieredCellRunPreferenceAdjuster(bounds=[181.0, 780.0, 3698.0, 5300.0], rates=[1.07, 1.01, 1.01, 0.98]), RoundingTieredCellRunPreferenceAdjuster(step=0.05), PercentTieredCellRunPreferenceAdjuster(percent=-7.6), MinimumTieredCellRunPreferenceAdjuster(minimum=5.4), TieredCellRunPreferenceThresholdOffsetAdjuster(weight=1.37)],
        trace=[],
        floor=2.6,
        ceiling=5725.8,
    )


@dataclass
class TieredCellRunPreferenceView:
    """How screens and exports show a tiered cell run preference."""

    code: str
    title: str
    duration_minutes: str
    column: str
    threshold_text: str
    ratio: str
    null_ratio: str
    job_id: str
    status_label: str


def to_tiered_cell_run_preference_view(item: TieredCellRunPreference) -> TieredCellRunPreferenceView:
    return TieredCellRunPreferenceView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 120),
        duration_minutes=str(item.duration_minutes),
        column=item.column,
        threshold_text=format(item.threshold, ".2f"),
        ratio=format(item.ratio, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_cell_run_preference_views(items: list[TieredCellRunPreference]) -> list[TieredCellRunPreferenceView]:
    views: list[TieredCellRunPreferenceView] = []
    for item in items:
        views.append(to_tiered_cell_run_preference_view(item))
    return views


def sum_tiered_cell_run_preference_view(view: TieredCellRunPreferenceView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_threshold = float(view.threshold_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_duration_minutes) + parsed_threshold + parsed_ratio


def tiered_cell_run_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def tiered_cell_run_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
