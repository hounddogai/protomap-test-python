"""Seasonal cursor estimates: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalCursorEstimateStatus(StrEnum):
    """Where a seasonal cursor estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalCursorEstimate:
    """One seasonal cursor estimate, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    description: str
    external_ref: str
    region: str
    minimum: float
    source: str
    archived: bool
    retries: int
    status: SeasonalCursorEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCursorEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCursorEstimateStatus) -> bool:
        match self.status:
            case SeasonalCursorEstimateStatus.IDLE:
                match next_:
                    case SeasonalCursorEstimateStatus.WARMING:
                        return True
                return False
            case SeasonalCursorEstimateStatus.WARMING:
                return next_ == SeasonalCursorEstimateStatus.DRAINING
            case SeasonalCursorEstimateStatus.READY:
                match next_:
                    case SeasonalCursorEstimateStatus.DRAINING | SeasonalCursorEstimateStatus.STOPPED:
                        return True
                return False
            case SeasonalCursorEstimateStatus.DRAINING:
                match next_:
                    case SeasonalCursorEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCursorEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cursor estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(float(self.retries) + self.minimum, 2)

    def copy(self) -> SeasonalCursorEstimate:
        return SeasonalCursorEstimate(
            code=self.code,
            label=self.label,
            revision=self.revision,
            description=self.description,
            external_ref=self.external_ref,
            region=self.region,
            minimum=self.minimum,
            source=self.source,
            archived=self.archived,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_cursor_estimate(code: str, label: str) -> SeasonalCursorEstimate:
    """Starts a seasonal cursor estimate in status idle."""
    return SeasonalCursorEstimate(
        code=code,
        label=label,
        revision=0,
        description="",
        external_ref="",
        region="",
        minimum=0.0,
        source="",
        archived=False,
        retries=0,
        status=SeasonalCursorEstimateStatus.IDLE,
    )


class SeasonalCursorEstimateRule(Protocol):
    """A rule a seasonal cursor estimate must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCursorEstimate) -> list[str]: ...


@dataclass
class SeasonalCursorEstimateMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalCursorEstimate) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class SeasonalCursorEstimateArchivedGuardRule:
    limit: int

    def check(self, item: SeasonalCursorEstimate) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalCursorEstimateLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalCursorEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCursorEstimateValidator:
    """Runs every rule of a seasonal cursor estimate."""

    rules: list[SeasonalCursorEstimateRule]

    def validate(self, item: SeasonalCursorEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalCursorEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCursorEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cursor_estimate_validator() -> SeasonalCursorEstimateValidator:
    return SeasonalCursorEstimateValidator(
        rules=[SeasonalCursorEstimateMinimumRangeRule(min=0.4, max=4315.0), SeasonalCursorEstimateArchivedGuardRule(limit=1000), SeasonalCursorEstimateLabelLengthRule(max_length=120)],
    )


class SeasonalCursorEstimateAdjuster(Protocol):
    """One step of the seasonal cursor estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCursorEstimate, value: float) -> float: ...


@dataclass
class SeasonalCursorEstimateRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: SeasonalCursorEstimate, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class RoundingSeasonalCursorEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalCursorEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalCursorEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalCursorEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalCursorEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalCursorEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalCursorEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalCursorEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalCursorEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalCursorEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalCursorEstimateEngine:
    """Runs the seasonal cursor estimate steps in order and keeps a trace of each."""

    steps: list[SeasonalCursorEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalCursorEstimate) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[SeasonalCursorEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_cursor_estimate_engine(flags: Registry) -> SeasonalCursorEstimateEngine:
    return SeasonalCursorEstimateEngine(
        steps=[SeasonalCursorEstimateRevisionOffsetAdjuster(weight=1.09), RoundingSeasonalCursorEstimateAdjuster(step=0.5), PercentSeasonalCursorEstimateAdjuster(percent=17.9), TieredSeasonalCursorEstimateAdjuster(bounds=[4146.0, 5419.0, 5541.0, 7447.0], rates=[1.13, 1.09, 0.9, 1.03]), CapSeasonalCursorEstimateAdjuster(cap=44152.0), FlaggedSeasonalCursorEstimateAdjuster(flags=flags, flag="seasonal-cursor-estimate-legacy", percent=-9.7)],
        trace=[],
        floor=1.5,
        ceiling=53198.5,
    )


@dataclass
class SeasonalCursorEstimateView:
    """How screens and exports show a seasonal cursor estimate."""

    code: str
    label_text: str
    revision: str
    description: str
    external_ref: str
    region: str
    minimum: str
    source: str
    archived: str
    retries: str
    status_label: str


def to_seasonal_cursor_estimate_view(item: SeasonalCursorEstimate) -> SeasonalCursorEstimateView:
    return SeasonalCursorEstimateView(
        code=item.code,
        label_text=truncate(item.label, 80),
        revision=str(item.revision),
        description=item.description,
        external_ref=truncate(item.external_ref, 64),
        region=truncate(item.region, 80),
        minimum=format(item.minimum, ".2f"),
        source=item.source,
        archived=f"{item.archived}",
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_cursor_estimate_views(items: list[SeasonalCursorEstimate]) -> list[SeasonalCursorEstimateView]:
    views: list[SeasonalCursorEstimateView] = []
    for item in items:
        views.append(to_seasonal_cursor_estimate_view(item))
    return views


def sum_seasonal_cursor_estimate_view(view: SeasonalCursorEstimateView) -> float:
    parsed_revision = int(view.revision)
    parsed_minimum = float(view.minimum)
    parsed_retries = int(view.retries)
    return float(parsed_revision) + parsed_minimum + float(parsed_retries)


def seasonal_cursor_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99987.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99987.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_cursor_estimate(score: float) -> str:
    """Names the band a seasonal cursor estimate score falls in."""
    if score < 21.7:
        return "ok"
    if score < 77.1:
        return "critical"
    if score < 84.9:
        return "watch"
    return "elevated"
