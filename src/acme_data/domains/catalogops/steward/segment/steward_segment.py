"""Steward segments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StewardSegmentStatus(StrEnum):
    """Where a steward segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardSegment:
    """A steward segment as the steward team keeps it."""

    code: str
    title: str
    freshness_hours: int
    quantity: int
    ceiling: float
    maximum: float
    summary: str
    job_id: str
    status: StewardSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardSegmentStatus) -> bool:
        match self.status:
            case StewardSegmentStatus.CREATED:
                return next_ == StewardSegmentStatus.PUBLISHED
            case StewardSegmentStatus.VALIDATED:
                return next_ == StewardSegmentStatus.PUBLISHED
            case StewardSegmentStatus.PUBLISHED:
                match next_:
                    case StewardSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'steward segment'} {self.code}"

    def net_value(self) -> float:
        return round(self.ceiling + self.maximum, 2)

    def copy(self) -> StewardSegment:
        return StewardSegment(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            quantity=self.quantity,
            ceiling=self.ceiling,
            maximum=self.maximum,
            summary=self.summary,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_steward_segment(code: str, title: str) -> StewardSegment:
    """Starts a steward segment in status created."""
    return StewardSegment(
        code=code,
        title=title,
        freshness_hours=0,
        quantity=0,
        ceiling=0.0,
        maximum=0.0,
        summary="",
        job_id="",
        status=StewardSegmentStatus.CREATED,
    )


class StewardSegmentRule(Protocol):
    """A rule a steward segment must pass. Check returns its problems, or none."""

    def check(self, item: StewardSegment) -> list[str]: ...


@dataclass
class StewardSegmentJobIdLengthRule:
    max_length: int

    def check(self, item: StewardSegment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardSegmentRequiredJobIdRule:
    message: str

    def check(self, item: StewardSegment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardSegmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: StewardSegment) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardSegmentRequiredCodeRule:
    message: str

    def check(self, item: StewardSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StewardSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class StewardSegmentValidator:
    """Runs every rule of a steward segment."""

    rules: list[StewardSegmentRule]

    def validate(self, item: StewardSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_segment_validator() -> StewardSegmentValidator:
    return StewardSegmentValidator(
        rules=[StewardSegmentJobIdLengthRule(max_length=120), StewardSegmentRequiredJobIdRule(message="steward segment needs a value"), StewardSegmentMaximumRangeRule(min=3.2, max=1680.7), StewardSegmentRequiredCodeRule(message="steward segment needs an entry"), StewardSegmentAllowedCodeRule(allowed=[])],
    )


class StewardSegmentFactor(Protocol):
    """One step of the steward segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardSegment, value: float) -> float: ...


@dataclass
class TitleStewardSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StewardSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStewardSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStewardSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStewardSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardSegmentEngine:
    """Runs the steward segment steps in order and keeps a trace of each."""

    steps: list[StewardSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardSegment) -> float:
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

    def evaluate_all(self, items: list[StewardSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_segment_engine(flags: Registry) -> StewardSegmentEngine:
    return StewardSegmentEngine(
        steps=[TitleStewardSegmentAdjuster(factors={"retail": 1.31, "west": 1.29}), TieredStewardSegmentAdjuster(bounds=[1674.0, 7251.0], rates=[0.98, 1.18]), FlaggedStewardSegmentAdjuster(flags=flags, flag="steward-segment-rolling", percent=-4.6), PercentStewardSegmentAdjuster(percent=-23.4)],
        trace=[],
        floor=4.4,
        ceiling=69338.7,
    )


@dataclass
class StewardSegmentView:
    """How screens and exports show a steward segment."""

    code: str
    title_text: str
    freshness_hours: str
    quantity: str
    ceiling: str
    maximum: str
    summary_text: str
    job_id_text: str
    status_label: str


def to_steward_segment_view(item: StewardSegment) -> StewardSegmentView:
    return StewardSegmentView(
        code=item.code,
        title_text=truncate(item.title, 120),
        freshness_hours=str(item.freshness_hours),
        quantity=str(item.quantity),
        ceiling=format(item.ceiling, ".2f"),
        maximum=format(item.maximum, ".2f"),
        summary_text=item.summary,
        job_id_text=truncate(item.job_id, 64),
        status_label=f"{item.status}".upper(),
    )


def to_steward_segment_views(items: list[StewardSegment]) -> list[StewardSegmentView]:
    views: list[StewardSegmentView] = []
    for item in items:
        views.append(to_steward_segment_view(item))
    return views


def sum_steward_segment_view(view: StewardSegmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_quantity = int(view.quantity)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_freshness_hours) + float(parsed_quantity) + parsed_ceiling


def steward_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def steward_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
