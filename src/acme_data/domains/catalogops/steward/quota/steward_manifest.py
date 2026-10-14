"""Steward manifests: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StewardManifestStatus(StrEnum):
    """Where a steward manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StewardManifest:
    """A steward manifest as the steward team keeps it."""

    code: str
    label: str
    locale: str
    accuracy: float
    updated_at: int
    partition: str
    rate: float
    status: StewardManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StewardManifestStatus) -> bool:
        match self.status:
            case StewardManifestStatus.IDLE:
                return next_ == StewardManifestStatus.WARMING
            case StewardManifestStatus.WARMING:
                match next_:
                    case StewardManifestStatus.READY | StewardManifestStatus.DRAINING:
                        return True
                return False
            case StewardManifestStatus.READY:
                return next_ == StewardManifestStatus.DRAINING
            case StewardManifestStatus.DRAINING:
                return next_ == StewardManifestStatus.STOPPED
        return False

    def move_to(self, next_: StewardManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.updated_at) + self.rate, 2)

    def copy(self) -> StewardManifest:
        return StewardManifest(
            code=self.code,
            label=self.label,
            locale=self.locale,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            partition=self.partition,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_steward_manifest(code: str, label: str) -> StewardManifest:
    """Starts a steward manifest in status idle."""
    return StewardManifest(
        code=code,
        label=label,
        locale="",
        accuracy=0.0,
        updated_at=0,
        partition="",
        rate=0.0,
        status=StewardManifestStatus.IDLE,
    )


class StewardManifestAdjuster(Protocol):
    """One step of the steward manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardManifest, value: float) -> float: ...


@dataclass
class PercentStewardManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStewardManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStewardManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleStewardManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: StewardManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStewardManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardManifestEngine:
    """Runs the steward manifest steps in order and keeps a trace of each."""

    steps: list[StewardManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardManifest) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_manifest_engine() -> StewardManifestEngine:
    return StewardManifestEngine(
        steps=[PercentStewardManifestAdjuster(percent=23.5), TieredStewardManifestAdjuster(bounds=[1106.0, 8381.0], rates=[1.07, 0.95]), CapStewardManifestAdjuster(cap=40001.0), LocaleStewardManifestAdjuster(factors={"east": 0.99, "west": 0.96}), RoundingStewardManifestAdjuster(step=0.05)],
        trace=[],
        floor=3.4,
        ceiling=39406.4,
    )


@dataclass
class StewardManifestView:
    """How screens and exports show a steward manifest."""

    code: str
    label: str
    locale: str
    accuracy: str
    updated_at: str
    partition: str
    rate_text: str
    status_label: str


def to_steward_manifest_view(item: StewardManifest) -> StewardManifestView:
    return StewardManifestView(
        code=item.code,
        label=item.label,
        locale=item.locale,
        accuracy=format(item.accuracy, ".2f"),
        updated_at=str(item.updated_at),
        partition=item.partition,
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_steward_manifest_views(items: list[StewardManifest]) -> list[StewardManifestView]:
    views: list[StewardManifestView] = []
    for item in items:
        views.append(to_steward_manifest_view(item))
    return views


def sum_steward_manifest_view(view: StewardManifestView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_updated_at = int(view.updated_at)
    parsed_rate = float(view.rate_text)
    return parsed_accuracy + float(parsed_updated_at) + parsed_rate


def steward_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def steward_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_steward_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
