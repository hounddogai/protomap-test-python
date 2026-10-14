"""Seasonal measure bundles: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_variance.dimension_window import (
    DimensionWindow,
    dimension_window_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalMeasureBundleStatus(StrEnum):
    """Where a seasonal measure bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalMeasureBundle:
    """A seasonal measure bundle as the measure team keeps it."""

    code: str
    label: str
    threshold: float
    created_at: int
    timezone: str
    updated_at: int
    status: SeasonalMeasureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMeasureBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMeasureBundleStatus) -> bool:
        match self.status:
            case SeasonalMeasureBundleStatus.PLANNED:
                return next_ == SeasonalMeasureBundleStatus.SCHEDULED or next_ == SeasonalMeasureBundleStatus.IN_PROGRESS
            case SeasonalMeasureBundleStatus.SCHEDULED:
                return next_ == SeasonalMeasureBundleStatus.COMPLETED or next_ == SeasonalMeasureBundleStatus.CANCELLED
            case SeasonalMeasureBundleStatus.IN_PROGRESS:
                match next_:
                    case SeasonalMeasureBundleStatus.CANCELLED:
                        return True
                return False
            case SeasonalMeasureBundleStatus.COMPLETED:
                match next_:
                    case SeasonalMeasureBundleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMeasureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal measure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_volume(self) -> float:
        return round(float(self.created_at) - float(self.updated_at), 2)

    def copy(self) -> SeasonalMeasureBundle:
        return SeasonalMeasureBundle(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            created_at=self.created_at,
            timezone=self.timezone,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_measure_bundle(code: str, label: str) -> SeasonalMeasureBundle:
    """Starts a seasonal measure bundle in status planned."""
    return SeasonalMeasureBundle(
        code=code,
        label=label,
        threshold=0.0,
        created_at=0,
        timezone="",
        updated_at=0,
        status=SeasonalMeasureBundleStatus.PLANNED,
    )


class SeasonalMeasureBundleStep(Protocol):
    """One step of the seasonal measure bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMeasureBundle, value: float) -> float: ...


@dataclass
class PercentSeasonalMeasureBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalMeasureBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalMeasureBundleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SeasonalMeasureBundle, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class FlaggedSeasonalMeasureBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalMeasureBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalMeasureBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalMeasureBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalMeasureBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalMeasureBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalMeasureBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalMeasureBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalMeasureBundleEngine:
    """Runs the seasonal measure bundle steps in order and keeps a trace of each."""

    steps: list[SeasonalMeasureBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalMeasureBundle) -> float:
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

    def evaluate_all(self, items: list[SeasonalMeasureBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_measure_bundle_engine(flags: Registry) -> SeasonalMeasureBundleEngine:
    return SeasonalMeasureBundleEngine(
        steps=[PercentSeasonalMeasureBundleAdjuster(percent=-23.0), SeasonalMeasureBundleThresholdOffsetAdjuster(weight=0.26), FlaggedSeasonalMeasureBundleAdjuster(flags=flags, flag="seasonal-measure-bundle-global", percent=-7.1), TieredSeasonalMeasureBundleAdjuster(bounds=[5826.0, 5938.0], rates=[1.03, 1.09]), RoundingSeasonalMeasureBundleAdjuster(step=5.0), CapSeasonalMeasureBundleAdjuster(cap=7133.0)],
        trace=[],
        floor=4.8,
        ceiling=68267.4,
    )


def normalize_seasonal_measure_bundle_code(code: str) -> str:
    """Puts a seasonal measure bundle code in its canonical SMB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMB-"):
        return clean
    return f"SMB-{clean.replace(' ', '-')}"


def seasonal_measure_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41673.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41673.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_measure_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-measure-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_measure_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_dimension_windows_for_bundle(items: list[DimensionWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_seasonal_measure_bundles_from_window(items: list[DimensionWindow]) -> list[SeasonalMeasureBundle]:
    out: list[SeasonalMeasureBundle] = []
    for item in items:
        derived = new_seasonal_measure_bundle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_seasonal_measure_bundle(item: SeasonalMeasureBundle) -> float:
    return dimension_window_weight(9, True)
