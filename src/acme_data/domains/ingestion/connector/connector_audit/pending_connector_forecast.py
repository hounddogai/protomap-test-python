"""Pending connector forecasts: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class PendingConnectorForecastStatus(StrEnum):
    """Where a pending connector forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingConnectorForecast:
    """A pending connector forecast. Its code is unique within a tenant."""

    code: str
    title: str
    discount: float
    rate: float
    job_id: str
    ceiling: float
    retries: int
    tags: list[str]
    row_count: int
    duration_minutes: int
    status: PendingConnectorForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConnectorForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingConnectorForecastStatus) -> bool:
        match self.status:
            case PendingConnectorForecastStatus.IDLE:
                return next_ == PendingConnectorForecastStatus.READY or next_ == PendingConnectorForecastStatus.DRAINING
            case PendingConnectorForecastStatus.WARMING:
                return next_ == PendingConnectorForecastStatus.DRAINING
            case PendingConnectorForecastStatus.READY:
                match next_:
                    case PendingConnectorForecastStatus.STOPPED:
                        return True
                return False
            case PendingConnectorForecastStatus.DRAINING:
                return next_ == PendingConnectorForecastStatus.STOPPED
        return False

    def move_to(self, next_: PendingConnectorForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending connector forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending connector forecast'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) + float(self.row_count), 2)

    def copy(self) -> PendingConnectorForecast:
        return PendingConnectorForecast(
            code=self.code,
            title=self.title,
            discount=self.discount,
            rate=self.rate,
            job_id=self.job_id,
            ceiling=self.ceiling,
            retries=self.retries,
            tags=self.tags,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_connector_forecast(code: str, title: str) -> PendingConnectorForecast:
    """Starts a pending connector forecast in status idle."""
    return PendingConnectorForecast(
        code=code,
        title=title,
        discount=0.0,
        rate=0.0,
        job_id="",
        ceiling=0.0,
        retries=0,
        tags=[],
        row_count=0,
        duration_minutes=0,
        status=PendingConnectorForecastStatus.IDLE,
    )


class PendingConnectorForecastRule(Protocol):
    """A rule a pending connector forecast must pass. Check returns its problems, or none."""

    def check(self, item: PendingConnectorForecast) -> list[str]: ...


@dataclass
class PendingConnectorForecastCodePrefixRule:
    prefix: str

    def check(self, item: PendingConnectorForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingConnectorForecastJobIdLengthRule:
    max_length: int

    def check(self, item: PendingConnectorForecast) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConnectorForecastRequiredTitleRule:
    message: str

    def check(self, item: PendingConnectorForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConnectorForecastValidator:
    """Runs every rule of a pending connector forecast."""

    rules: list[PendingConnectorForecastRule]

    def validate(self, item: PendingConnectorForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingConnectorForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConnectorForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_connector_forecast_validator() -> PendingConnectorForecastValidator:
    return PendingConnectorForecastValidator(
        rules=[PendingConnectorForecastCodePrefixRule(prefix="Q"), PendingConnectorForecastJobIdLengthRule(max_length=255), PendingConnectorForecastRequiredTitleRule(message="pending connector forecast needs a value")],
    )


class PendingConnectorForecastAdjuster(Protocol):
    """One step of the pending connector forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingConnectorForecast, value: float) -> float: ...


@dataclass
class PendingConnectorForecastDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: PendingConnectorForecast, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumPendingConnectorForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingConnectorForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPendingConnectorForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingConnectorForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingConnectorForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingConnectorForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitlePendingConnectorForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingConnectorForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingConnectorForecastEngine:
    """Runs the pending connector forecast steps in order and keeps a trace of each."""

    steps: list[PendingConnectorForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingConnectorForecast) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[PendingConnectorForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_connector_forecast_engine(flags: Registry) -> PendingConnectorForecastEngine:
    return PendingConnectorForecastEngine(
        steps=[PendingConnectorForecastDurationMinutesOffsetAdjuster(weight=0.84), MinimumPendingConnectorForecastAdjuster(minimum=35.1), FlaggedPendingConnectorForecastAdjuster(flags=flags, flag="pending-connector-forecast-default", percent=1.0), TieredPendingConnectorForecastAdjuster(bounds=[3736.0, 4425.0, 7431.0], rates=[1.12, 1.06, 0.97]), TitlePendingConnectorForecastAdjuster(factors={"online": 0.72, "south": 0.81, "west": 0.98})],
        trace=[],
        floor=1.7,
        ceiling=27031.0,
    )


def normalize_pending_connector_forecast_code(code: str) -> str:
    """Puts a pending connector forecast code in its canonical PCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCF-"):
        return clean
    return f"PCF-{clean.replace(' ', '-')}"


def pending_connector_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_pending_connector_forecast(score: float) -> str:
    """Names the band a pending connector forecast score falls in."""
    if score < 7.7:
        return "medium"
    if score < 16.6:
        return "high"
    if score < 45.3:
        return "low"
    return "ok"
