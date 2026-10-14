"""Capped cache entry overrides: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedCacheEntryOverrideStatus(StrEnum):
    """Where a capped cache entry override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedCacheEntryOverride:
    """A capped cache entry override. Its code is unique within a tenant."""

    code: str
    label: str
    region: str
    partition: str
    timezone: str
    ceiling: float
    watermark: int
    margin: float
    threshold: float
    status: CappedCacheEntryOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCacheEntryOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedCacheEntryOverrideStatus) -> bool:
        match self.status:
            case CappedCacheEntryOverrideStatus.NEW:
                match next_:
                    case CappedCacheEntryOverrideStatus.RUNNING:
                        return True
                return False
            case CappedCacheEntryOverrideStatus.QUEUED:
                return next_ == CappedCacheEntryOverrideStatus.DONE
            case CappedCacheEntryOverrideStatus.RUNNING:
                match next_:
                    case CappedCacheEntryOverrideStatus.DONE | CappedCacheEntryOverrideStatus.FAILED:
                        return True
                return False
            case CappedCacheEntryOverrideStatus.DONE:
                return next_ == CappedCacheEntryOverrideStatus.FAILED
        return False

    def move_to(self, next_: CappedCacheEntryOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cache entry override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.watermark) * self.margin, 2)

    def copy(self) -> CappedCacheEntryOverride:
        return CappedCacheEntryOverride(
            code=self.code,
            label=self.label,
            region=self.region,
            partition=self.partition,
            timezone=self.timezone,
            ceiling=self.ceiling,
            watermark=self.watermark,
            margin=self.margin,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_cache_entry_override(code: str, label: str) -> CappedCacheEntryOverride:
    """Starts a capped cache entry override in status new."""
    return CappedCacheEntryOverride(
        code=code,
        label=label,
        region="",
        partition="",
        timezone="",
        ceiling=0.0,
        watermark=0,
        margin=0.0,
        threshold=0.0,
        status=CappedCacheEntryOverrideStatus.NEW,
    )


class CappedCacheEntryOverrideRule(Protocol):
    """A rule a capped cache entry override must pass. Check returns its problems, or none."""

    def check(self, item: CappedCacheEntryOverride) -> list[str]: ...


@dataclass
class CappedCacheEntryOverrideRequiredPartitionRule:
    message: str

    def check(self, item: CappedCacheEntryOverride) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCacheEntryOverrideThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CappedCacheEntryOverride) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class CappedCacheEntryOverrideAllowedRegionRule:
    allowed: list[str]

    def check(self, item: CappedCacheEntryOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is expired"]
        return []


@dataclass
class CappedCacheEntryOverrideWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CappedCacheEntryOverride) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCacheEntryOverrideLabelLengthRule:
    max_length: int

    def check(self, item: CappedCacheEntryOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCacheEntryOverrideRequiredRegionRule:
    message: str

    def check(self, item: CappedCacheEntryOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCacheEntryOverrideValidator:
    """Runs every rule of a capped cache entry override."""

    rules: list[CappedCacheEntryOverrideRule]

    def validate(self, item: CappedCacheEntryOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCacheEntryOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCacheEntryOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cache_entry_override_validator() -> CappedCacheEntryOverrideValidator:
    return CappedCacheEntryOverrideValidator(
        rules=[CappedCacheEntryOverrideRequiredPartitionRule(message="capped cache entry override needs a value"), CappedCacheEntryOverrideThresholdRangeRule(min=2.8, max=3074.1), CappedCacheEntryOverrideAllowedRegionRule(allowed=[]), CappedCacheEntryOverrideWatermarkRangeRule(min=32, max=1000), CappedCacheEntryOverrideLabelLengthRule(max_length=32), CappedCacheEntryOverrideRequiredRegionRule(message="capped cache entry override needs a value")],
    )


class CappedCacheEntryOverrideAdjuster(Protocol):
    """One step of the capped cache entry override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCacheEntryOverride, value: float) -> float: ...


@dataclass
class CappedCacheEntryOverrideWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: CappedCacheEntryOverride, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class MinimumCappedCacheEntryOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCacheEntryOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedCacheEntryOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCacheEntryOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedCacheEntryOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCacheEntryOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCappedCacheEntryOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCacheEntryOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionCappedCacheEntryOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: CappedCacheEntryOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedCacheEntryOverrideEngine:
    """Runs the capped cache entry override steps in order and keeps a trace of each."""

    steps: list[CappedCacheEntryOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedCacheEntryOverride) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[CappedCacheEntryOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_cache_entry_override_engine(flags: Registry) -> CappedCacheEntryOverrideEngine:
    return CappedCacheEntryOverrideEngine(
        steps=[CappedCacheEntryOverrideWatermarkOffsetAdjuster(weight=0.89), MinimumCappedCacheEntryOverrideAdjuster(minimum=10.7), PercentCappedCacheEntryOverrideAdjuster(percent=9.4), TieredCappedCacheEntryOverrideAdjuster(bounds=[1657.0, 4524.0], rates=[0.84, 0.84]), FlaggedCappedCacheEntryOverrideAdjuster(flags=flags, flag="capped-cache-entry-override-batched", percent=4.6), RegionCappedCacheEntryOverrideAdjuster(factors={"north": 0.72})],
        trace=[],
        floor=2.7,
        ceiling=5189.6,
    )


def capped_cache_entry_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_cache_entry_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def capped_cache_entry_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_capped_cache_entry_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-cache-entry-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
