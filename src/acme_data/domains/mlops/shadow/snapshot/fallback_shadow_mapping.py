"""Fallback shadow mappings: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackShadowMappingStatus(StrEnum):
    """Where a fallback shadow mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackShadowMapping:
    """A fallback shadow mapping. Its code is unique within a tenant."""

    code: str
    name: str
    duration_minutes: int
    window_days: int
    null_ratio: float
    ends_at: int
    sample_rate: float
    discount: float
    budget: float
    sequence: int
    status: FallbackShadowMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackShadowMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackShadowMappingStatus) -> bool:
        match self.status:
            case FallbackShadowMappingStatus.CREATED:
                return next_ == FallbackShadowMappingStatus.VALIDATED or next_ == FallbackShadowMappingStatus.RETIRED
            case FallbackShadowMappingStatus.VALIDATED:
                match next_:
                    case FallbackShadowMappingStatus.PUBLISHED | FallbackShadowMappingStatus.RETIRED:
                        return True
                return False
            case FallbackShadowMappingStatus.PUBLISHED:
                match next_:
                    case FallbackShadowMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackShadowMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback shadow mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(self.discount - float(self.sequence), 2)

    def copy(self) -> FallbackShadowMapping:
        return FallbackShadowMapping(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            ends_at=self.ends_at,
            sample_rate=self.sample_rate,
            discount=self.discount,
            budget=self.budget,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_shadow_mapping(code: str, name: str) -> FallbackShadowMapping:
    """Starts a fallback shadow mapping in status created."""
    return FallbackShadowMapping(
        code=code,
        name=name,
        duration_minutes=0,
        window_days=0,
        null_ratio=0.0,
        ends_at=0,
        sample_rate=0.0,
        discount=0.0,
        budget=0.0,
        sequence=0,
        status=FallbackShadowMappingStatus.CREATED,
    )


class FallbackShadowMappingRule(Protocol):
    """A rule a fallback shadow mapping must pass. Check returns its problems, or none."""

    def check(self, item: FallbackShadowMapping) -> list[str]: ...


@dataclass
class FallbackShadowMappingCodePrefixRule:
    prefix: str

    def check(self, item: FallbackShadowMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackShadowMappingEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackShadowMapping) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class FallbackShadowMappingDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackShadowMapping) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class FallbackShadowMappingValidator:
    """Runs every rule of a fallback shadow mapping."""

    rules: list[FallbackShadowMappingRule]

    def validate(self, item: FallbackShadowMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackShadowMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackShadowMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_shadow_mapping_validator() -> FallbackShadowMappingValidator:
    return FallbackShadowMappingValidator(
        rules=[FallbackShadowMappingCodePrefixRule(prefix="X"), FallbackShadowMappingEndsAtRangeRule(min=16, max=32), FallbackShadowMappingDurationMinutesRangeRule(min=32, max=64)],
    )


class FallbackShadowMappingModifier(Protocol):
    """One step of the fallback shadow mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackShadowMapping, value: float) -> float: ...


@dataclass
class MinimumFallbackShadowMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackShadowMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameFallbackShadowMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackShadowMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackShadowMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackShadowMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackShadowMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackShadowMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFallbackShadowMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackShadowMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackShadowMappingEngine:
    """Runs the fallback shadow mapping steps in order and keeps a trace of each."""

    steps: list[FallbackShadowMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackShadowMapping) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackShadowMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_shadow_mapping_engine(flags: Registry) -> FallbackShadowMappingEngine:
    return FallbackShadowMappingEngine(
        steps=[MinimumFallbackShadowMappingAdjuster(minimum=5.5), NameFallbackShadowMappingAdjuster(factors={"west": 1.26, "north": 1.38}), TieredFallbackShadowMappingAdjuster(bounds=[4167.0, 8888.0], rates=[1.16, 0.81]), FlaggedFallbackShadowMappingAdjuster(flags=flags, flag="fallback-shadow-mapping-lenient", percent=9.3), PercentFallbackShadowMappingAdjuster(percent=-10.8)],
        trace=[],
        floor=1.0,
        ceiling=30496.6,
    )


def classify_fallback_shadow_mapping(score: float) -> str:
    """Names the band a fallback shadow mapping score falls in."""
    if score < 45.6:
        return "critical"
    if score < 56.1:
        return "ok"
    if score < 77.9:
        return "high"
    if score < 97.7:
        return "elevated"
    return "low"


def fallback_shadow_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def fallback_shadow_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
