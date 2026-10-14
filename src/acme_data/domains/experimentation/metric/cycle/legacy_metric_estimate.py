"""Legacy metric estimates: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.assignment.exposure_checkpoint import exposure_checkpoint_weight
from acme_data.domains.experimentation.exposure.assignment.exposure_group import ExposureGroup
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class LegacyMetricEstimateStatus(StrEnum):
    """Where a legacy metric estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyMetricEstimate:
    """One legacy metric estimate, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    summary: str
    created_at: int
    status: LegacyMetricEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMetricEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyMetricEstimateStatus) -> bool:
        match self.status:
            case LegacyMetricEstimateStatus.CREATED:
                match next_:
                    case LegacyMetricEstimateStatus.PUBLISHED:
                        return True
                return False
            case LegacyMetricEstimateStatus.VALIDATED:
                match next_:
                    case LegacyMetricEstimateStatus.PUBLISHED:
                        return True
                return False
            case LegacyMetricEstimateStatus.PUBLISHED:
                match next_:
                    case LegacyMetricEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMetricEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy metric estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy metric estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> LegacyMetricEstimate:
        return LegacyMetricEstimate(
            code=self.code,
            title=self.title,
            source=self.source,
            summary=self.summary,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_metric_estimate(code: str, title: str) -> LegacyMetricEstimate:
    """Starts a legacy metric estimate in status created."""
    return LegacyMetricEstimate(
        code=code,
        title=title,
        source="",
        summary="",
        created_at=0,
        status=LegacyMetricEstimateStatus.CREATED,
    )


class LegacyMetricEstimateRule(Protocol):
    """A rule a legacy metric estimate must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMetricEstimate) -> list[str]: ...


@dataclass
class LegacyMetricEstimateSummaryLengthRule:
    max_length: int

    def check(self, item: LegacyMetricEstimate) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricEstimateRequiredSourceRule:
    message: str

    def check(self, item: LegacyMetricEstimate) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricEstimateRequiredCodeRule:
    message: str

    def check(self, item: LegacyMetricEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricEstimateCodePrefixRule:
    prefix: str

    def check(self, item: LegacyMetricEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyMetricEstimateCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMetricEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricEstimateRequiredSummaryRule:
    message: str

    def check(self, item: LegacyMetricEstimate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricEstimateValidator:
    """Runs every rule of a legacy metric estimate."""

    rules: list[LegacyMetricEstimateRule]

    def validate(self, item: LegacyMetricEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMetricEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMetricEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_metric_estimate_validator() -> LegacyMetricEstimateValidator:
    return LegacyMetricEstimateValidator(
        rules=[LegacyMetricEstimateSummaryLengthRule(max_length=3600), LegacyMetricEstimateRequiredSourceRule(message="legacy metric estimate needs an entry"), LegacyMetricEstimateRequiredCodeRule(message="legacy metric estimate needs a value"), LegacyMetricEstimateCodePrefixRule(prefix="OPS"), LegacyMetricEstimateCodeLengthRule(max_length=86400), LegacyMetricEstimateRequiredSummaryRule(message="legacy metric estimate needs a value")],
    )


class LegacyMetricEstimateFactor(Protocol):
    """One step of the legacy metric estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMetricEstimate, value: float) -> float: ...


@dataclass
class CapLegacyMetricEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyMetricEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyMetricEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyMetricEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyMetricEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyMetricEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyMetricEstimateEngine:
    """Runs the legacy metric estimate steps in order and keeps a trace of each."""

    steps: list[LegacyMetricEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyMetricEstimate) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyMetricEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_metric_estimate_engine(flags: Registry) -> LegacyMetricEstimateEngine:
    return LegacyMetricEstimateEngine(
        steps=[CapLegacyMetricEstimateAdjuster(cap=14629.0), TieredLegacyMetricEstimateAdjuster(bounds=[402.0, 1503.0, 4459.0, 8857.0], rates=[1.02, 0.9, 1.17, 1.12]), FlaggedLegacyMetricEstimateAdjuster(flags=flags, flag="legacy-metric-estimate-rolling", percent=6.7)],
        trace=[],
        floor=3.9,
        ceiling=93409.3,
    )


def legacy_metric_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_legacy_metric_estimate_code(code: str) -> str:
    """Puts a legacy metric estimate code in its canonical LME- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LME-"):
        return clean
    return f"LME-{clean.replace(' ', '-')}"


def summarize_exposure_groups_for_estimate(items: list[ExposureGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_metric_estimates_from_group(items: list[ExposureGroup]) -> list[LegacyMetricEstimate]:
    out: list[LegacyMetricEstimate] = []
    for item in items:
        derived = new_legacy_metric_estimate(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_legacy_metric_estimate(item: LegacyMetricEstimate) -> float:
    return exposure_checkpoint_weight(2, True)
