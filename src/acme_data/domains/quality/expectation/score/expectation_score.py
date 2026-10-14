"""Expectation scores: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.review.incident_milestone import IncidentMilestone
from acme_data.domains.quality.incident.review.incident_policy import normalize_incident_policy_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationScoreStatus(StrEnum):
    """Where a expectation score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExpectationScore:
    """One expectation score, with what the planners need to act on it."""

    code: str
    name: str
    revision: int
    segment: str
    batch_size: int
    status: ExpectationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationScoreStatus) -> bool:
        match self.status:
            case ExpectationScoreStatus.CREATED:
                match next_:
                    case ExpectationScoreStatus.VALIDATED:
                        return True
                return False
            case ExpectationScoreStatus.VALIDATED:
                return next_ == ExpectationScoreStatus.PUBLISHED or next_ == ExpectationScoreStatus.RETIRED
            case ExpectationScoreStatus.PUBLISHED:
                return next_ == ExpectationScoreStatus.RETIRED
        return False

    def move_to(self, next_: ExpectationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(float(self.batch_size) - float(self.revision), 2)

    def copy(self) -> ExpectationScore:
        return ExpectationScore(
            code=self.code,
            name=self.name,
            revision=self.revision,
            segment=self.segment,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_expectation_score(code: str, name: str) -> ExpectationScore:
    """Starts a expectation score in status created."""
    return ExpectationScore(
        code=code,
        name=name,
        revision=0,
        segment="",
        batch_size=0,
        status=ExpectationScoreStatus.CREATED,
    )


class ExpectationScoreRule(Protocol):
    """A rule a expectation score must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationScore) -> list[str]: ...


@dataclass
class ExpectationScoreBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationScore) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationScoreRequiredSegmentRule:
    message: str

    def check(self, item: ExpectationScore) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationScoreCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationScoreSegmentLengthRule:
    max_length: int

    def check(self, item: ExpectationScore) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationScoreValidator:
    """Runs every rule of a expectation score."""

    rules: list[ExpectationScoreRule]

    def validate(self, item: ExpectationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_score_validator() -> ExpectationScoreValidator:
    return ExpectationScoreValidator(
        rules=[ExpectationScoreBatchSizeRangeRule(min=80, max=3600), ExpectationScoreRequiredSegmentRule(message="expectation score needs this field"), ExpectationScoreCodeLengthRule(max_length=120), ExpectationScoreSegmentLengthRule(max_length=86400)],
    )


class ExpectationScoreAdjuster(Protocol):
    """One step of the expectation score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationScore, value: float) -> float: ...


@dataclass
class TieredExpectationScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExpectationScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExpectationScoreBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ExpectationScore, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CapExpectationScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExpectationScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedExpectationScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationScoreEngine:
    """Runs the expectation score steps in order and keeps a trace of each."""

    steps: list[ExpectationScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationScore) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_score_engine(flags: Registry) -> ExpectationScoreEngine:
    return ExpectationScoreEngine(
        steps=[TieredExpectationScoreAdjuster(bounds=[1375.0, 1470.0, 7246.0, 7943.0], rates=[1.15, 0.8, 0.91, 1.01]), MinimumExpectationScoreAdjuster(minimum=1.0), ExpectationScoreBatchSizeOffsetAdjuster(weight=1.5), CapExpectationScoreAdjuster(cap=30183.0), PercentExpectationScoreAdjuster(percent=0.2), FlaggedExpectationScoreAdjuster(flags=flags, flag="expectation-score-regional", percent=8.3)],
        trace=[],
        floor=4.5,
        ceiling=8406.1,
    )


@dataclass
class ExpectationScoreReport:
    """Totals of expectation scores by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_expectation_score_report(
    title: str,
    items: list[ExpectationScore],
    clock: Clock,
) -> ExpectationScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def expectation_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_expectation_score(score: float) -> str:
    """Names the band a expectation score score falls in."""
    if score < 2.8:
        return "minimal"
    if score < 7.1:
        return "medium"
    return "critical"


def expectation_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def expectation_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17480.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17480.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_incident_milestones_for_score(items: list[IncidentMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_expectation_scores_from_milestone(items: list[IncidentMilestone]) -> list[ExpectationScore]:
    out: list[ExpectationScore] = []
    for item in items:
        derived = new_expectation_score(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_expectation_score(item: ExpectationScore) -> str:
    return normalize_incident_policy_code(item.code)
