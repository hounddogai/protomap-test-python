"""Default topic baselines: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultTopicBaselineStatus(StrEnum):
    """Where a default topic baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultTopicBaseline:
    """The record of a default topic baseline and its current status."""

    code: str
    name: str
    budget: float
    column: str
    sample_rate: float
    external_ref: str
    status: DefaultTopicBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTopicBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultTopicBaselineStatus) -> bool:
        match self.status:
            case DefaultTopicBaselineStatus.PROPOSED:
                match next_:
                    case DefaultTopicBaselineStatus.REJECTED | DefaultTopicBaselineStatus.WITHDRAWN:
                        return True
                return False
            case DefaultTopicBaselineStatus.APPROVED:
                match next_:
                    case DefaultTopicBaselineStatus.REJECTED | DefaultTopicBaselineStatus.WITHDRAWN:
                        return True
                return False
            case DefaultTopicBaselineStatus.REJECTED:
                match next_:
                    case DefaultTopicBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultTopicBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default topic baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_value(self) -> float:
        return round(self.sample_rate - self.budget, 2)

    def copy(self) -> DefaultTopicBaseline:
        return DefaultTopicBaseline(
            code=self.code,
            name=self.name,
            budget=self.budget,
            column=self.column,
            sample_rate=self.sample_rate,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_topic_baseline(code: str, name: str) -> DefaultTopicBaseline:
    """Starts a default topic baseline in status proposed."""
    return DefaultTopicBaseline(
        code=code,
        name=name,
        budget=0.0,
        column="",
        sample_rate=0.0,
        external_ref="",
        status=DefaultTopicBaselineStatus.PROPOSED,
    )


class DefaultTopicBaselineRule(Protocol):
    """A rule a default topic baseline must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTopicBaseline) -> list[str]: ...


@dataclass
class DefaultTopicBaselineRequiredCodeRule:
    message: str

    def check(self, item: DefaultTopicBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTopicBaselineColumnLengthRule:
    max_length: int

    def check(self, item: DefaultTopicBaseline) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTopicBaselineNameLengthRule:
    max_length: int

    def check(self, item: DefaultTopicBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTopicBaselineAllowedColumnRule:
    allowed: list[str]

    def check(self, item: DefaultTopicBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is expired"]
        return []


@dataclass
class DefaultTopicBaselineExternalRefLengthRule:
    max_length: int

    def check(self, item: DefaultTopicBaseline) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTopicBaselineValidator:
    """Runs every rule of a default topic baseline."""

    rules: list[DefaultTopicBaselineRule]

    def validate(self, item: DefaultTopicBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTopicBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTopicBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_topic_baseline_validator() -> DefaultTopicBaselineValidator:
    return DefaultTopicBaselineValidator(
        rules=[DefaultTopicBaselineRequiredCodeRule(message="default topic baseline needs a value"), DefaultTopicBaselineColumnLengthRule(max_length=120), DefaultTopicBaselineNameLengthRule(max_length=80), DefaultTopicBaselineAllowedColumnRule(allowed=[]), DefaultTopicBaselineExternalRefLengthRule(max_length=1000)],
    )


class DefaultTopicBaselineStep(Protocol):
    """One step of the default topic baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTopicBaseline, value: float) -> float: ...


@dataclass
class CapDefaultTopicBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultTopicBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultTopicBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultTopicBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultTopicBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultTopicBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultTopicBaselineSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: DefaultTopicBaseline, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class NameDefaultTopicBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultTopicBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultTopicBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultTopicBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultTopicBaselineEngine:
    """Runs the default topic baseline steps in order and keeps a trace of each."""

    steps: list[DefaultTopicBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultTopicBaseline) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultTopicBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_topic_baseline_engine(flags: Registry) -> DefaultTopicBaselineEngine:
    return DefaultTopicBaselineEngine(
        steps=[CapDefaultTopicBaselineAdjuster(cap=30053.0), FlaggedDefaultTopicBaselineAdjuster(flags=flags, flag="default-topic-baseline-tiered", percent=9.8), TieredDefaultTopicBaselineAdjuster(bounds=[4503.0, 5077.0], rates=[0.86, 1.17]), DefaultTopicBaselineSampleRateOffsetAdjuster(weight=1.5), NameDefaultTopicBaselineAdjuster(factors={"online": 1.04, "south": 1.3}), RoundingDefaultTopicBaselineAdjuster(step=1.0)],
        trace=[],
        floor=1.4,
        ceiling=73798.0,
    )


def classify_default_topic_baseline(score: float) -> str:
    """Names the band a default topic baseline score falls in."""
    if score < 1.6:
        return "minimal"
    if score < 24.5:
        return "medium"
    if score < 62.5:
        return "critical"
    return "ok"


def default_topic_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
