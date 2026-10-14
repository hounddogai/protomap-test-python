"""Lenient dimension plans: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LenientDimensionPlanStatus(StrEnum):
    """Where a lenient dimension plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientDimensionPlan:
    """One lenient dimension plan, with what the planners need to act on it."""

    code: str
    title: str
    ceiling: float
    bytes_scanned: int
    channel: str
    unit: str
    score: float
    version: int
    null_ratio: float
    segment: str
    rate: float
    status: LenientDimensionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDimensionPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientDimensionPlanStatus) -> bool:
        match self.status:
            case LenientDimensionPlanStatus.NEW:
                return next_ == LenientDimensionPlanStatus.FAILED
            case LenientDimensionPlanStatus.QUEUED:
                return next_ == LenientDimensionPlanStatus.DONE or next_ == LenientDimensionPlanStatus.FAILED
            case LenientDimensionPlanStatus.RUNNING:
                return next_ == LenientDimensionPlanStatus.DONE or next_ == LenientDimensionPlanStatus.FAILED
            case LenientDimensionPlanStatus.DONE:
                match next_:
                    case LenientDimensionPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDimensionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dimension plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(self.rate - float(self.bytes_scanned), 2)

    def copy(self) -> LenientDimensionPlan:
        return LenientDimensionPlan(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            unit=self.unit,
            score=self.score,
            version=self.version,
            null_ratio=self.null_ratio,
            segment=self.segment,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_dimension_plan(code: str, title: str) -> LenientDimensionPlan:
    """Starts a lenient dimension plan in status new."""
    return LenientDimensionPlan(
        code=code,
        title=title,
        ceiling=0.0,
        bytes_scanned=0,
        channel="",
        unit="",
        score=0.0,
        version=0,
        null_ratio=0.0,
        segment="",
        rate=0.0,
        status=LenientDimensionPlanStatus.NEW,
    )


class LenientDimensionPlanRule(Protocol):
    """A rule a lenient dimension plan must pass. Check returns its problems, or none."""

    def check(self, item: LenientDimensionPlan) -> list[str]: ...


@dataclass
class LenientDimensionPlanCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LenientDimensionPlan) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class LenientDimensionPlanCodePrefixRule:
    prefix: str

    def check(self, item: LenientDimensionPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientDimensionPlanAllowedChannelRule:
    allowed: list[str]

    def check(self, item: LenientDimensionPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is missing"]
        return []


@dataclass
class LenientDimensionPlanValidator:
    """Runs every rule of a lenient dimension plan."""

    rules: list[LenientDimensionPlanRule]

    def validate(self, item: LenientDimensionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientDimensionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDimensionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dimension_plan_validator() -> LenientDimensionPlanValidator:
    return LenientDimensionPlanValidator(
        rules=[LenientDimensionPlanCeilingRangeRule(min=2.6, max=4315.3), LenientDimensionPlanCodePrefixRule(prefix="ACM"), LenientDimensionPlanAllowedChannelRule(allowed=["weighted", "manual"])],
    )


class LenientDimensionPlanFactor(Protocol):
    """One step of the lenient dimension plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDimensionPlan, value: float) -> float: ...


@dataclass
class LenientDimensionPlanNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: LenientDimensionPlan, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class FlaggedLenientDimensionPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientDimensionPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientDimensionPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientDimensionPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelLenientDimensionPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientDimensionPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientDimensionPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientDimensionPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientDimensionPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientDimensionPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientDimensionPlanEngine:
    """Runs the lenient dimension plan steps in order and keeps a trace of each."""

    steps: list[LenientDimensionPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientDimensionPlan) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientDimensionPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_dimension_plan_engine(flags: Registry) -> LenientDimensionPlanEngine:
    return LenientDimensionPlanEngine(
        steps=[LenientDimensionPlanNullRatioOffsetAdjuster(weight=1.82), FlaggedLenientDimensionPlanAdjuster(flags=flags, flag="lenient-dimension-plan-seasonal", percent=0.5), RoundingLenientDimensionPlanAdjuster(step=1.0), ChannelLenientDimensionPlanAdjuster(factors={"east": 1.26, "north": 1.35, "online": 1.07}), PercentLenientDimensionPlanAdjuster(percent=4.8), CapLenientDimensionPlanAdjuster(cap=32143.0)],
        trace=[],
        floor=0.6,
        ceiling=35971.8,
    )


def normalize_lenient_dimension_plan_code(code: str) -> str:
    """Puts a lenient dimension plan code in its canonical LDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDP-"):
        return clean
    return f"LDP-{clean.replace(' ', '-')}"


def lenient_dimension_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73409.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73409.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_dimension_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_lenient_dimension_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
