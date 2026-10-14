"""Capped join path forecasts: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.estimate.join_path_summary import join_path_summary_bucket
from acme_data.domains.semantic.join_path.estimate.scheduled_join_path_allocation import ScheduledJoinPathAllocation
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedJoinPathForecastStatus(StrEnum):
    """Where a capped join path forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedJoinPathForecast:
    """One capped join path forecast, with what the planners need to act on it."""

    code: str
    label: str
    expires_at: int
    rate: float
    schema_version: int
    status: CappedJoinPathForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedJoinPathForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedJoinPathForecastStatus) -> bool:
        match self.status:
            case CappedJoinPathForecastStatus.PLANNED:
                return next_ == CappedJoinPathForecastStatus.SCHEDULED or next_ == CappedJoinPathForecastStatus.IN_PROGRESS
            case CappedJoinPathForecastStatus.SCHEDULED:
                return next_ == CappedJoinPathForecastStatus.CANCELLED
            case CappedJoinPathForecastStatus.IN_PROGRESS:
                match next_:
                    case CappedJoinPathForecastStatus.CANCELLED:
                        return True
                return False
            case CappedJoinPathForecastStatus.COMPLETED:
                return next_ == CappedJoinPathForecastStatus.CANCELLED
        return False

    def move_to(self, next_: CappedJoinPathForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped join path forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.schema_version) * self.rate, 2)

    def copy(self) -> CappedJoinPathForecast:
        return CappedJoinPathForecast(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            rate=self.rate,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_join_path_forecast(code: str, label: str) -> CappedJoinPathForecast:
    """Starts a capped join path forecast in status planned."""
    return CappedJoinPathForecast(
        code=code,
        label=label,
        expires_at=0,
        rate=0.0,
        schema_version=0,
        status=CappedJoinPathForecastStatus.PLANNED,
    )


class CappedJoinPathForecastRule(Protocol):
    """A rule a capped join path forecast must pass. Check returns its problems, or none."""

    def check(self, item: CappedJoinPathForecast) -> list[str]: ...


@dataclass
class CappedJoinPathForecastRequiredCodeRule:
    message: str

    def check(self, item: CappedJoinPathForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedJoinPathForecastAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedJoinPathForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class CappedJoinPathForecastRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedJoinPathForecast) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CappedJoinPathForecastCodePrefixRule:
    prefix: str

    def check(self, item: CappedJoinPathForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedJoinPathForecastExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedJoinPathForecast) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedJoinPathForecastSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedJoinPathForecast) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CappedJoinPathForecastValidator:
    """Runs every rule of a capped join path forecast."""

    rules: list[CappedJoinPathForecastRule]

    def validate(self, item: CappedJoinPathForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedJoinPathForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedJoinPathForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_join_path_forecast_validator() -> CappedJoinPathForecastValidator:
    return CappedJoinPathForecastValidator(
        rules=[CappedJoinPathForecastRequiredCodeRule(message="capped join path forecast needs this field"), CappedJoinPathForecastAllowedCodeRule(allowed=["regional"]), CappedJoinPathForecastRateRangeRule(min=5.8, max=3393.5), CappedJoinPathForecastCodePrefixRule(prefix="ACM"), CappedJoinPathForecastExpiresAtRangeRule(min=1000, max=3600), CappedJoinPathForecastSchemaVersionRangeRule(min=64, max=1000)],
    )


class CappedJoinPathForecastModifier(Protocol):
    """One step of the capped join path forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedJoinPathForecast, value: float) -> float: ...


@dataclass
class PercentCappedJoinPathForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedJoinPathForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedJoinPathForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedJoinPathForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedJoinPathForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedJoinPathForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedJoinPathForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedJoinPathForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedJoinPathForecastEngine:
    """Runs the capped join path forecast steps in order and keeps a trace of each."""

    steps: list[CappedJoinPathForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedJoinPathForecast) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[CappedJoinPathForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_join_path_forecast_engine(flags: Registry) -> CappedJoinPathForecastEngine:
    return CappedJoinPathForecastEngine(
        steps=[PercentCappedJoinPathForecastAdjuster(percent=-22.4), FlaggedCappedJoinPathForecastAdjuster(flags=flags, flag="capped-join-path-forecast-global", percent=9.6), RoundingCappedJoinPathForecastAdjuster(step=1.0), TieredCappedJoinPathForecastAdjuster(bounds=[2344.0, 2363.0], rates=[1.05, 1.14])],
        trace=[],
        floor=4.0,
        ceiling=5043.4,
    )


def classify_capped_join_path_forecast(score: float) -> str:
    """Names the band a capped join path forecast score falls in."""
    if score < 16.3:
        return "minimal"
    if score < 62.7:
        return "high"
    if score < 84.2:
        return "medium"
    return "elevated"


def probe_capped_join_path_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-join-path-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_join_path_forecast_code(code: str) -> str:
    """Puts a capped join path forecast code in its canonical CJPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CJPF-"):
        return clean
    return f"CJPF-{clean.replace(' ', '-')}"


def capped_join_path_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_scheduled_join_path_allocations_for_forecast(
    items: list[ScheduledJoinPathAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_join_path_forecasts_from_allocation(
    items: list[ScheduledJoinPathAllocation],
) -> list[CappedJoinPathForecast]:
    out: list[CappedJoinPathForecast] = []
    for item in items:
        derived = new_capped_join_path_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_capped_join_path_forecast(item: CappedJoinPathForecast) -> str:
    return join_path_summary_bucket(item.weighted_volume())
