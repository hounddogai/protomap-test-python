"""Manual chargeback scores: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualChargebackScoreStatus(StrEnum):
    """Where a manual chargeback score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualChargebackScore:
    """One manual chargeback score, with what the planners need to act on it."""

    code: str
    title: str
    partition: str
    drift: float
    reviewer: str
    status: ManualChargebackScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualChargebackScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualChargebackScoreStatus) -> bool:
        match self.status:
            case ManualChargebackScoreStatus.OPEN:
                return next_ == ManualChargebackScoreStatus.RESOLVED or next_ == ManualChargebackScoreStatus.REOPENED
            case ManualChargebackScoreStatus.IN_REVIEW:
                return next_ == ManualChargebackScoreStatus.ARCHIVED
            case ManualChargebackScoreStatus.RESOLVED:
                return next_ == ManualChargebackScoreStatus.ARCHIVED
            case ManualChargebackScoreStatus.REOPENED:
                return next_ == ManualChargebackScoreStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualChargebackScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual chargeback score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> ManualChargebackScore:
        return ManualChargebackScore(
            code=self.code,
            title=self.title,
            partition=self.partition,
            drift=self.drift,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_chargeback_score(code: str, title: str) -> ManualChargebackScore:
    """Starts a manual chargeback score in status open."""
    return ManualChargebackScore(
        code=code,
        title=title,
        partition="",
        drift=0.0,
        reviewer="",
        status=ManualChargebackScoreStatus.OPEN,
    )


class ManualChargebackScoreRule(Protocol):
    """A rule a manual chargeback score must pass. Check returns its problems, or none."""

    def check(self, item: ManualChargebackScore) -> list[str]: ...


@dataclass
class ManualChargebackScoreAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ManualChargebackScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is stale"]
        return []


@dataclass
class ManualChargebackScoreTitleLengthRule:
    max_length: int

    def check(self, item: ManualChargebackScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualChargebackScoreReviewerLengthRule:
    max_length: int

    def check(self, item: ManualChargebackScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualChargebackScoreCodePrefixRule:
    prefix: str

    def check(self, item: ManualChargebackScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualChargebackScoreRequiredPartitionRule:
    message: str

    def check(self, item: ManualChargebackScore) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: ManualChargebackScore) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ManualChargebackScoreValidator:
    """Runs every rule of a manual chargeback score."""

    rules: list[ManualChargebackScoreRule]

    def validate(self, item: ManualChargebackScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualChargebackScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualChargebackScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_chargeback_score_validator() -> ManualChargebackScoreValidator:
    return ManualChargebackScoreValidator(
        rules=[ManualChargebackScoreAllowedPartitionRule(allowed=["lenient", "seasonal"]), ManualChargebackScoreTitleLengthRule(max_length=1000), ManualChargebackScoreReviewerLengthRule(max_length=3600), ManualChargebackScoreCodePrefixRule(prefix="OPS"), ManualChargebackScoreRequiredPartitionRule(message="manual chargeback score needs a value"), ManualChargebackScoreDriftRangeRule(min=0.1, max=3508.4)],
    )


class ManualChargebackScoreFactor(Protocol):
    """One step of the manual chargeback score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualChargebackScore, value: float) -> float: ...


@dataclass
class TieredManualChargebackScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualChargebackScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualChargebackScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualChargebackScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleManualChargebackScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualChargebackScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualChargebackScoreDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ManualChargebackScore, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class RoundingManualChargebackScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualChargebackScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualChargebackScoreEngine:
    """Runs the manual chargeback score steps in order and keeps a trace of each."""

    steps: list[ManualChargebackScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualChargebackScore) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ManualChargebackScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_chargeback_score_engine() -> ManualChargebackScoreEngine:
    return ManualChargebackScoreEngine(
        steps=[TieredManualChargebackScoreAdjuster(bounds=[383.0, 3515.0], rates=[0.95, 0.98]), MinimumManualChargebackScoreAdjuster(minimum=6.8), TitleManualChargebackScoreAdjuster(factors={"central": 1.34}), ManualChargebackScoreDriftOffsetAdjuster(weight=0.24), RoundingManualChargebackScoreAdjuster(step=0.05)],
        trace=[],
        floor=3.7,
        ceiling=62611.1,
    )


@dataclass
class ManualChargebackScoreReport:
    """Totals of manual chargeback scores by title."""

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


def build_manual_chargeback_score_report(
    title: str,
    items: list[ManualChargebackScore],
    clock: Clock,
) -> ManualChargebackScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualChargebackScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_manual_chargeback_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-chargeback-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_chargeback_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33138.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33138.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_manual_chargeback_score(score: float) -> str:
    """Names the band a manual chargeback score score falls in."""
    if score < 1.3:
        return "critical"
    if score < 61.9:
        return "medium"
    if score < 71.3:
        return "high"
    return "low"


def manual_chargeback_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
