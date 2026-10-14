"""Rolling variant estimates: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.exception.pending_experiment_exception import (
    classify_pending_experiment_exception,
)
from acme_data.domains.experimentation.experiment.exception.weighted_experiment_agreement import (
    WeightedExperimentAgreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingVariantEstimateStatus(StrEnum):
    """Where a rolling variant estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingVariantEstimate:
    """A rolling variant estimate as the variant team keeps it."""

    code: str
    title: str
    source: str
    version: int
    capacity: int
    drift: float
    schema_version: int
    status: RollingVariantEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingVariantEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingVariantEstimateStatus) -> bool:
        match self.status:
            case RollingVariantEstimateStatus.OPEN:
                return next_ == RollingVariantEstimateStatus.REOPENED or next_ == RollingVariantEstimateStatus.ARCHIVED
            case RollingVariantEstimateStatus.IN_REVIEW:
                match next_:
                    case RollingVariantEstimateStatus.REOPENED:
                        return True
                return False
            case RollingVariantEstimateStatus.RESOLVED:
                match next_:
                    case RollingVariantEstimateStatus.ARCHIVED:
                        return True
                return False
            case RollingVariantEstimateStatus.REOPENED:
                match next_:
                    case RollingVariantEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingVariantEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling variant estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'rolling variant estimate'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.drift + float(self.schema_version), 2)

    def copy(self) -> RollingVariantEstimate:
        return RollingVariantEstimate(
            code=self.code,
            title=self.title,
            source=self.source,
            version=self.version,
            capacity=self.capacity,
            drift=self.drift,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_variant_estimate(code: str, title: str) -> RollingVariantEstimate:
    """Starts a rolling variant estimate in status open."""
    return RollingVariantEstimate(
        code=code,
        title=title,
        source="",
        version=0,
        capacity=0,
        drift=0.0,
        schema_version=0,
        status=RollingVariantEstimateStatus.OPEN,
    )


class RollingVariantEstimateRule(Protocol):
    """A rule a rolling variant estimate must pass. Check returns its problems, or none."""

    def check(self, item: RollingVariantEstimate) -> list[str]: ...


@dataclass
class RollingVariantEstimateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingVariantEstimate) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingVariantEstimateTitleLengthRule:
    max_length: int

    def check(self, item: RollingVariantEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingVariantEstimateDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingVariantEstimate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class RollingVariantEstimateCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollingVariantEstimate) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingVariantEstimateValidator:
    """Runs every rule of a rolling variant estimate."""

    rules: list[RollingVariantEstimateRule]

    def validate(self, item: RollingVariantEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingVariantEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingVariantEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_variant_estimate_validator() -> RollingVariantEstimateValidator:
    return RollingVariantEstimateValidator(
        rules=[RollingVariantEstimateSchemaVersionRangeRule(min=1000, max=1000), RollingVariantEstimateTitleLengthRule(max_length=32), RollingVariantEstimateDriftRangeRule(min=7.9, max=675.5), RollingVariantEstimateCapacityRangeRule(min=80, max=3600)],
    )


class RollingVariantEstimateStep(Protocol):
    """One step of the rolling variant estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingVariantEstimate, value: float) -> float: ...


@dataclass
class CapRollingVariantEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingVariantEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceRollingVariantEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: RollingVariantEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingVariantEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingVariantEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingVariantEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingVariantEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingVariantEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingVariantEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingVariantEstimateEngine:
    """Runs the rolling variant estimate steps in order and keeps a trace of each."""

    steps: list[RollingVariantEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingVariantEstimate) -> float:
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

    def evaluate_all(self, items: list[RollingVariantEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_variant_estimate_engine() -> RollingVariantEstimateEngine:
    return RollingVariantEstimateEngine(
        steps=[CapRollingVariantEstimateAdjuster(cap=49863.0), SourceRollingVariantEstimateAdjuster(factors={"central": 1.09, "east": 1.32, "north": 1.3}), TieredRollingVariantEstimateAdjuster(bounds=[225.0, 731.0, 6906.0, 7881.0], rates=[0.86, 0.98, 0.82, 0.87]), RoundingRollingVariantEstimateAdjuster(step=0.5), PercentRollingVariantEstimateAdjuster(percent=-14.8)],
        trace=[],
        floor=1.6,
        ceiling=85420.7,
    )


@dataclass
class RollingVariantEstimateReport:
    """Totals of rolling variant estimates by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_rolling_variant_estimate_report(
    title: str,
    items: list[RollingVariantEstimate],
    clock: Clock,
) -> RollingVariantEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingVariantEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rolling_variant_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-variant-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rolling_variant_estimate(score: float) -> str:
    """Names the band a rolling variant estimate score falls in."""
    if score < 41.6:
        return "critical"
    if score < 99.8:
        return "watch"
    return "low"


def merge_rolling_variant_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_variant_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87195.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87195.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_experiment_agreements_for_estimate(
    items: list[WeightedExperimentAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_rolling_variant_estimates_from_agreement(
    items: list[WeightedExperimentAgreement],
) -> list[RollingVariantEstimate]:
    out: list[RollingVariantEstimate] = []
    for item in items:
        derived = new_rolling_variant_estimate(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_rolling_variant_estimate(item: RollingVariantEstimate) -> str:
    return classify_pending_experiment_exception(item.weighted_volume())
