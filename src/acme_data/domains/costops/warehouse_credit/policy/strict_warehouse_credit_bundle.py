"""Strict warehouse credit bundles: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictWarehouseCreditBundleStatus(StrEnum):
    """Where a strict warehouse credit bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictWarehouseCreditBundle:
    """A strict warehouse credit bundle. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    bytes_scanned: int
    reviewer: str
    ratio: float
    external_ref: str
    owner_id: str
    freshness_hours: int
    name: str
    status: StrictWarehouseCreditBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictWarehouseCreditBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictWarehouseCreditBundleStatus) -> bool:
        match self.status:
            case StrictWarehouseCreditBundleStatus.NEW:
                return next_ == StrictWarehouseCreditBundleStatus.QUEUED
            case StrictWarehouseCreditBundleStatus.QUEUED:
                return next_ == StrictWarehouseCreditBundleStatus.RUNNING
            case StrictWarehouseCreditBundleStatus.RUNNING:
                return next_ == StrictWarehouseCreditBundleStatus.FAILED
            case StrictWarehouseCreditBundleStatus.DONE:
                return next_ == StrictWarehouseCreditBundleStatus.FAILED
        return False

    def move_to(self, next_: StrictWarehouseCreditBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict warehouse credit bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_load(self) -> float:
        return round(self.ratio - float(self.freshness_hours), 2)

    def copy(self) -> StrictWarehouseCreditBundle:
        return StrictWarehouseCreditBundle(
            code=self.code,
            title=self.title,
            channel=self.channel,
            bytes_scanned=self.bytes_scanned,
            reviewer=self.reviewer,
            ratio=self.ratio,
            external_ref=self.external_ref,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_warehouse_credit_bundle(code: str, title: str) -> StrictWarehouseCreditBundle:
    """Starts a strict warehouse credit bundle in status new."""
    return StrictWarehouseCreditBundle(
        code=code,
        title=title,
        channel="",
        bytes_scanned=0,
        reviewer="",
        ratio=0.0,
        external_ref="",
        owner_id="",
        freshness_hours=0,
        name="",
        status=StrictWarehouseCreditBundleStatus.NEW,
    )


class StrictWarehouseCreditBundleStep(Protocol):
    """One step of the strict warehouse credit bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictWarehouseCreditBundle, value: float) -> float: ...


@dataclass
class RoundingStrictWarehouseCreditBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictWarehouseCreditBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelStrictWarehouseCreditBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: StrictWarehouseCreditBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictWarehouseCreditBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictWarehouseCreditBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictWarehouseCreditBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictWarehouseCreditBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictWarehouseCreditBundleFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: StrictWarehouseCreditBundle, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentStrictWarehouseCreditBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictWarehouseCreditBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictWarehouseCreditBundleEngine:
    """Runs the strict warehouse credit bundle steps in order and keeps a trace of each."""

    steps: list[StrictWarehouseCreditBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictWarehouseCreditBundle) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[StrictWarehouseCreditBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_warehouse_credit_bundle_engine(flags: Registry) -> StrictWarehouseCreditBundleEngine:
    return StrictWarehouseCreditBundleEngine(
        steps=[RoundingStrictWarehouseCreditBundleAdjuster(step=5.0), ChannelStrictWarehouseCreditBundleAdjuster(factors={"west": 1.21}), TieredStrictWarehouseCreditBundleAdjuster(bounds=[2476.0, 7789.0], rates=[1.01, 1.09]), FlaggedStrictWarehouseCreditBundleAdjuster(flags=flags, flag="strict-warehouse-credit-bundle-manual", percent=-4.3), StrictWarehouseCreditBundleFreshnessHoursOffsetAdjuster(weight=0.68), PercentStrictWarehouseCreditBundleAdjuster(percent=0.2)],
        trace=[],
        floor=4.0,
        ceiling=70840.7,
    )


def normalize_strict_warehouse_credit_bundle_code(code: str) -> str:
    """Puts a strict warehouse credit bundle code in its canonical SWCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SWCB-"):
        return clean
    return f"SWCB-{clean.replace(' ', '-')}"


def probe_strict_warehouse_credit_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-warehouse-credit-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
