"""Partition plan targets: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.quota.partition_plan_budget import partition_plan_budget_weight
from acme_data.domains.streaming.partition_plan.quota.partition_plan_rollup import PartitionPlanRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanTargetStatus(StrEnum):
    """Where a partition plan target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PartitionPlanTarget:
    """A partition plan target. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    job_id: str
    region: str
    ends_at: int
    weight: float
    status: PartitionPlanTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanTargetStatus) -> bool:
        match self.status:
            case PartitionPlanTargetStatus.NEW:
                match next_:
                    case PartitionPlanTargetStatus.RUNNING | PartitionPlanTargetStatus.FAILED:
                        return True
                return False
            case PartitionPlanTargetStatus.QUEUED:
                return next_ == PartitionPlanTargetStatus.FAILED
            case PartitionPlanTargetStatus.RUNNING:
                match next_:
                    case PartitionPlanTargetStatus.FAILED:
                        return True
                return False
            case PartitionPlanTargetStatus.DONE:
                return next_ == PartitionPlanTargetStatus.FAILED
        return False

    def move_to(self, next_: PartitionPlanTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.ends_at) + self.weight, 2)

    def copy(self) -> PartitionPlanTarget:
        return PartitionPlanTarget(
            code=self.code,
            label=self.label,
            visible=self.visible,
            job_id=self.job_id,
            region=self.region,
            ends_at=self.ends_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_partition_plan_target(code: str, label: str) -> PartitionPlanTarget:
    """Starts a partition plan target in status new."""
    return PartitionPlanTarget(
        code=code,
        label=label,
        visible=False,
        job_id="",
        region="",
        ends_at=0,
        weight=0.0,
        status=PartitionPlanTargetStatus.NEW,
    )


class PartitionPlanTargetRule(Protocol):
    """A rule a partition plan target must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanTarget) -> list[str]: ...


@dataclass
class PartitionPlanTargetRequiredJobIdRule:
    message: str

    def check(self, item: PartitionPlanTarget) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanTargetJobIdLengthRule:
    max_length: int

    def check(self, item: PartitionPlanTarget) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanTargetRegionLengthRule:
    max_length: int

    def check(self, item: PartitionPlanTarget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanTargetValidator:
    """Runs every rule of a partition plan target."""

    rules: list[PartitionPlanTargetRule]

    def validate(self, item: PartitionPlanTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_target_validator() -> PartitionPlanTargetValidator:
    return PartitionPlanTargetValidator(
        rules=[PartitionPlanTargetRequiredJobIdRule(message="partition plan target needs an entry"), PartitionPlanTargetJobIdLengthRule(max_length=255), PartitionPlanTargetRegionLengthRule(max_length=255)],
    )


class PartitionPlanTargetAdjuster(Protocol):
    """One step of the partition plan target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanTarget, value: float) -> float: ...


@dataclass
class RegionPartitionPlanTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PartitionPlanTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPartitionPlanTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPartitionPlanTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanTargetEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: PartitionPlanTarget, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredPartitionPlanTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPartitionPlanTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PartitionPlanTargetEngine:
    """Runs the partition plan target steps in order and keeps a trace of each."""

    steps: list[PartitionPlanTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PartitionPlanTarget) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PartitionPlanTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_partition_plan_target_engine() -> PartitionPlanTargetEngine:
    return PartitionPlanTargetEngine(
        steps=[RegionPartitionPlanTargetAdjuster(factors={"south": 1.39, "retail": 1.01, "north": 0.74}), MinimumPartitionPlanTargetAdjuster(minimum=6.2), PercentPartitionPlanTargetAdjuster(percent=15.8), PartitionPlanTargetEndsAtOffsetAdjuster(weight=1.66), TieredPartitionPlanTargetAdjuster(bounds=[1663.0, 4639.0, 6557.0, 6618.0], rates=[0.83, 1.18, 0.8, 1.07]), RoundingPartitionPlanTargetAdjuster(step=1.0)],
        trace=[],
        floor=2.4,
        ceiling=57523.2,
    )


@dataclass
class PartitionPlanTargetView:
    """How screens and exports show a partition plan target."""

    code: str
    label_text: str
    visible: str
    job_id: str
    region_text: str
    ends_at: str
    weight: str
    status_label: str


def to_partition_plan_target_view(item: PartitionPlanTarget) -> PartitionPlanTargetView:
    return PartitionPlanTargetView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 80),
        visible=f"{item.visible}",
        job_id=truncate(item.job_id, 80),
        region_text=item.region,
        ends_at=str(item.ends_at),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_target_views(items: list[PartitionPlanTarget]) -> list[PartitionPlanTargetView]:
    views: list[PartitionPlanTargetView] = []
    for item in items:
        views.append(to_partition_plan_target_view(item))
    return views


def sum_partition_plan_target_view(view: PartitionPlanTargetView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_weight = float(view.weight)
    return float(parsed_ends_at) + parsed_weight


@dataclass
class PartitionPlanTargetReport:
    """Totals of partition plan targets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_partition_plan_target_report(
    title: str,
    items: list[PartitionPlanTarget],
    clock: Clock,
) -> PartitionPlanTargetReport:
    groups: dict[str, list[PartitionPlanTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return PartitionPlanTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_partition_plan_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_partition_plan_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_partition_plan_rollups_for_target(items: list[PartitionPlanRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_partition_plan_targets_from_rollup(items: list[PartitionPlanRollup]) -> list[PartitionPlanTarget]:
    out: list[PartitionPlanTarget] = []
    for item in items:
        derived = new_partition_plan_target(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_partition_plan_target(item: PartitionPlanTarget) -> float:
    return partition_plan_budget_weight(2, True)
