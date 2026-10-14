"""Primary training run metrics: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryTrainingRunMetricStatus(StrEnum):
    """Where a primary training run metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryTrainingRunMetric:
    """A primary training run metric as the training run team keeps it."""

    code: str
    label: str
    updated_at: int
    job_id: str
    source: str
    approved: bool
    ends_at: int
    status: PrimaryTrainingRunMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTrainingRunMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryTrainingRunMetricStatus) -> bool:
        match self.status:
            case PrimaryTrainingRunMetricStatus.CREATED:
                match next_:
                    case PrimaryTrainingRunMetricStatus.RETIRED:
                        return True
                return False
            case PrimaryTrainingRunMetricStatus.VALIDATED:
                match next_:
                    case PrimaryTrainingRunMetricStatus.RETIRED:
                        return True
                return False
            case PrimaryTrainingRunMetricStatus.PUBLISHED:
                match next_:
                    case PrimaryTrainingRunMetricStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryTrainingRunMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary training run metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary training run metric'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.ends_at) * float(self.updated_at), 2)

    def copy(self) -> PrimaryTrainingRunMetric:
        return PrimaryTrainingRunMetric(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            job_id=self.job_id,
            source=self.source,
            approved=self.approved,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_training_run_metric(code: str, label: str) -> PrimaryTrainingRunMetric:
    """Starts a primary training run metric in status created."""
    return PrimaryTrainingRunMetric(
        code=code,
        label=label,
        updated_at=0,
        job_id="",
        source="",
        approved=False,
        ends_at=0,
        status=PrimaryTrainingRunMetricStatus.CREATED,
    )


class PrimaryTrainingRunMetricRule(Protocol):
    """A rule a primary training run metric must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTrainingRunMetric) -> list[str]: ...


@dataclass
class PrimaryTrainingRunMetricApprovedGuardRule:
    limit: int

    def check(self, item: PrimaryTrainingRunMetric) -> list[str]:
        if item.approved and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryTrainingRunMetricSourceLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunMetric) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunMetricRequiredJobIdRule:
    message: str

    def check(self, item: PrimaryTrainingRunMetric) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunMetricRequiredCodeRule:
    message: str

    def check(self, item: PrimaryTrainingRunMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunMetricUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryTrainingRunMetric) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryTrainingRunMetricValidator:
    """Runs every rule of a primary training run metric."""

    rules: list[PrimaryTrainingRunMetricRule]

    def validate(self, item: PrimaryTrainingRunMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryTrainingRunMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTrainingRunMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_training_run_metric_validator() -> PrimaryTrainingRunMetricValidator:
    return PrimaryTrainingRunMetricValidator(
        rules=[PrimaryTrainingRunMetricApprovedGuardRule(limit=255), PrimaryTrainingRunMetricSourceLengthRule(max_length=255), PrimaryTrainingRunMetricRequiredJobIdRule(message="primary training run metric needs an entry"), PrimaryTrainingRunMetricRequiredCodeRule(message="primary training run metric needs this field"), PrimaryTrainingRunMetricUpdatedAtRangeRule(min=64, max=64)],
    )


class PrimaryTrainingRunMetricModifier(Protocol):
    """One step of the primary training run metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryTrainingRunMetric, value: float) -> float: ...


@dataclass
class MinimumPrimaryTrainingRunMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryTrainingRunMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryTrainingRunMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryTrainingRunMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourcePrimaryTrainingRunMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryTrainingRunMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryTrainingRunMetricEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: PrimaryTrainingRunMetric, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredPrimaryTrainingRunMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryTrainingRunMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryTrainingRunMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryTrainingRunMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryTrainingRunMetricEngine:
    """Runs the primary training run metric steps in order and keeps a trace of each."""

    steps: list[PrimaryTrainingRunMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryTrainingRunMetric) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[PrimaryTrainingRunMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_training_run_metric_engine() -> PrimaryTrainingRunMetricEngine:
    return PrimaryTrainingRunMetricEngine(
        steps=[MinimumPrimaryTrainingRunMetricAdjuster(minimum=1.3), PercentPrimaryTrainingRunMetricAdjuster(percent=20.5), SourcePrimaryTrainingRunMetricAdjuster(factors={"central": 0.93, "west": 1.0, "north": 1.09}), PrimaryTrainingRunMetricEndsAtOffsetAdjuster(weight=1.04), TieredPrimaryTrainingRunMetricAdjuster(bounds=[5955.0, 9075.0], rates=[1.13, 0.86]), RoundingPrimaryTrainingRunMetricAdjuster(step=1.0)],
        trace=[],
        floor=1.1,
        ceiling=76335.3,
    )


@dataclass
class PrimaryTrainingRunMetricReport:
    """Totals of primary training run metrics by source."""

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


def build_primary_training_run_metric_report(
    title: str,
    items: list[PrimaryTrainingRunMetric],
    clock: Clock,
) -> PrimaryTrainingRunMetricReport:
    groups: dict[str, list[PrimaryTrainingRunMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryTrainingRunMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return PrimaryTrainingRunMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_training_run_metric_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_primary_training_run_metric_code(code: str) -> str:
    """Puts a primary training run metric code in its canonical PTRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PTRM-"):
        return clean
    return f"PTRM-{clean.replace(' ', '-')}"


def probe_primary_training_run_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-training-run-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
