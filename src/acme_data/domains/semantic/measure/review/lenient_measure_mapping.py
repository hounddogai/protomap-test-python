"""Lenient measure mappings: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientMeasureMappingStatus(StrEnum):
    """Where a lenient measure mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientMeasureMapping:
    """One lenient measure mapping, with what the planners need to act on it."""

    code: str
    label: str
    limit: int
    locale: str
    attributes: dict[str, str]
    model_id: str
    null_ratio: float
    ratio: float
    unit: str
    grace_days: int
    score: float
    status: LenientMeasureMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMeasureMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientMeasureMappingStatus) -> bool:
        match self.status:
            case LenientMeasureMappingStatus.OPEN:
                match next_:
                    case LenientMeasureMappingStatus.RESOLVED:
                        return True
                return False
            case LenientMeasureMappingStatus.IN_REVIEW:
                match next_:
                    case LenientMeasureMappingStatus.REOPENED:
                        return True
                return False
            case LenientMeasureMappingStatus.RESOLVED:
                match next_:
                    case LenientMeasureMappingStatus.REOPENED | LenientMeasureMappingStatus.ARCHIVED:
                        return True
                return False
            case LenientMeasureMappingStatus.REOPENED:
                match next_:
                    case LenientMeasureMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMeasureMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient measure mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.ratio * float(self.limit), 2)

    def copy(self) -> LenientMeasureMapping:
        return LenientMeasureMapping(
            code=self.code,
            label=self.label,
            limit=self.limit,
            locale=self.locale,
            attributes=self.attributes,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            ratio=self.ratio,
            unit=self.unit,
            grace_days=self.grace_days,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_measure_mapping(code: str, label: str) -> LenientMeasureMapping:
    """Starts a lenient measure mapping in status open."""
    return LenientMeasureMapping(
        code=code,
        label=label,
        limit=0,
        locale="",
        attributes={},
        model_id="",
        null_ratio=0.0,
        ratio=0.0,
        unit="",
        grace_days=0,
        score=0.0,
        status=LenientMeasureMappingStatus.OPEN,
    )


class LenientMeasureMappingRule(Protocol):
    """A rule a lenient measure mapping must pass. Check returns its problems, or none."""

    def check(self, item: LenientMeasureMapping) -> list[str]: ...


@dataclass
class LenientMeasureMappingLabelLengthRule:
    max_length: int

    def check(self, item: LenientMeasureMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureMappingAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientMeasureMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class LenientMeasureMappingRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientMeasureMapping) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientMeasureMappingCodeLengthRule:
    max_length: int

    def check(self, item: LenientMeasureMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureMappingLocaleLengthRule:
    max_length: int

    def check(self, item: LenientMeasureMapping) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureMappingRequiredCodeRule:
    message: str

    def check(self, item: LenientMeasureMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureMappingValidator:
    """Runs every rule of a lenient measure mapping."""

    rules: list[LenientMeasureMappingRule]

    def validate(self, item: LenientMeasureMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientMeasureMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMeasureMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_measure_mapping_validator() -> LenientMeasureMappingValidator:
    return LenientMeasureMappingValidator(
        rules=[LenientMeasureMappingLabelLengthRule(max_length=80), LenientMeasureMappingAllowedLabelRule(allowed=["tiered", "adaptive", "default"]), LenientMeasureMappingRatioRangeRule(min=2.8, max=4192.9), LenientMeasureMappingCodeLengthRule(max_length=80), LenientMeasureMappingLocaleLengthRule(max_length=64), LenientMeasureMappingRequiredCodeRule(message="lenient measure mapping needs an entry")],
    )


class LenientMeasureMappingStep(Protocol):
    """One step of the lenient measure mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientMeasureMapping, value: float) -> float: ...


@dataclass
class FlaggedLenientMeasureMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientMeasureMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientMeasureMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientMeasureMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientMeasureMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientMeasureMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientMeasureMappingEngine:
    """Runs the lenient measure mapping steps in order and keeps a trace of each."""

    steps: list[LenientMeasureMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientMeasureMapping) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[LenientMeasureMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_measure_mapping_engine(flags: Registry) -> LenientMeasureMappingEngine:
    return LenientMeasureMappingEngine(
        steps=[FlaggedLenientMeasureMappingAdjuster(flags=flags, flag="lenient-measure-mapping-manual", percent=-8.3), CapLenientMeasureMappingAdjuster(cap=25429.0), TieredLenientMeasureMappingAdjuster(bounds=[254.0, 1132.0, 5620.0, 7302.0], rates=[0.99, 1.19, 0.96, 1.0])],
        trace=[],
        floor=4.5,
        ceiling=76894.7,
    )


def merge_lenient_measure_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_measure_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def lenient_measure_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
