"""Weighted classification scores: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedClassificationScoreStatus(StrEnum):
    """Where a weighted classification score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedClassificationScore:
    """A weighted classification score. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    version: int
    attempts: int
    status: WeightedClassificationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedClassificationScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedClassificationScoreStatus) -> bool:
        match self.status:
            case WeightedClassificationScoreStatus.IDLE:
                match next_:
                    case WeightedClassificationScoreStatus.STOPPED:
                        return True
                return False
            case WeightedClassificationScoreStatus.WARMING:
                match next_:
                    case WeightedClassificationScoreStatus.READY | WeightedClassificationScoreStatus.STOPPED:
                        return True
                return False
            case WeightedClassificationScoreStatus.READY:
                return next_ == WeightedClassificationScoreStatus.STOPPED
            case WeightedClassificationScoreStatus.DRAINING:
                return next_ == WeightedClassificationScoreStatus.STOPPED
        return False

    def move_to(self, next_: WeightedClassificationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted classification score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(float(self.attempts) * float(self.version), 2)

    def copy(self) -> WeightedClassificationScore:
        return WeightedClassificationScore(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            version=self.version,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_classification_score(code: str, title: str) -> WeightedClassificationScore:
    """Starts a weighted classification score in status idle."""
    return WeightedClassificationScore(
        code=code,
        title=title,
        contact_email="",
        version=0,
        attempts=0,
        status=WeightedClassificationScoreStatus.IDLE,
    )


class WeightedClassificationScoreRule(Protocol):
    """A rule a weighted classification score must pass. Check returns its problems, or none."""

    def check(self, item: WeightedClassificationScore) -> list[str]: ...


@dataclass
class WeightedClassificationScoreRequiredTitleRule:
    message: str

    def check(self, item: WeightedClassificationScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedClassificationScoreAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: WeightedClassificationScore) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedClassificationScoreContactEmailLengthRule:
    max_length: int

    def check(self, item: WeightedClassificationScore) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedClassificationScoreVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedClassificationScore) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class WeightedClassificationScoreAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedClassificationScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class WeightedClassificationScoreCodePrefixRule:
    prefix: str

    def check(self, item: WeightedClassificationScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedClassificationScoreValidator:
    """Runs every rule of a weighted classification score."""

    rules: list[WeightedClassificationScoreRule]

    def validate(self, item: WeightedClassificationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedClassificationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedClassificationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_classification_score_validator() -> WeightedClassificationScoreValidator:
    return WeightedClassificationScoreValidator(
        rules=[WeightedClassificationScoreRequiredTitleRule(message="weighted classification score needs an entry"), WeightedClassificationScoreAttemptsRangeRule(min=16, max=16), WeightedClassificationScoreContactEmailLengthRule(max_length=255), WeightedClassificationScoreVersionRangeRule(min=255, max=86400), WeightedClassificationScoreAllowedTitleRule(allowed=["manual", "regional"]), WeightedClassificationScoreCodePrefixRule(prefix="OPS")],
    )


class WeightedClassificationScoreAdjuster(Protocol):
    """One step of the weighted classification score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedClassificationScore, value: float) -> float: ...


@dataclass
class FlaggedWeightedClassificationScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedClassificationScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleWeightedClassificationScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedClassificationScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedClassificationScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedClassificationScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedClassificationScoreVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: WeightedClassificationScore, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class WeightedClassificationScoreEngine:
    """Runs the weighted classification score steps in order and keeps a trace of each."""

    steps: list[WeightedClassificationScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedClassificationScore) -> float:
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

    def evaluate_all(self, items: list[WeightedClassificationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_classification_score_engine(flags: Registry) -> WeightedClassificationScoreEngine:
    return WeightedClassificationScoreEngine(
        steps=[FlaggedWeightedClassificationScoreAdjuster(flags=flags, flag="weighted-classification-score-rolling", percent=-1.9), TitleWeightedClassificationScoreAdjuster(factors={"retail": 0.84, "west": 1.27, "east": 1.05}), RoundingWeightedClassificationScoreAdjuster(step=1.0), WeightedClassificationScoreVersionOffsetAdjuster(weight=0.62)],
        trace=[],
        floor=4.8,
        ceiling=51419.8,
    )


@dataclass
class WeightedClassificationScoreReport:
    """Totals of weighted classification scores by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_weighted_classification_score_report(
    title: str,
    items: list[WeightedClassificationScore],
    clock: Clock,
) -> WeightedClassificationScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedClassificationScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_classification_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-classification-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_classification_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
