"""Partition plan notices: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PartitionPlanNoticeStatus(StrEnum):
    """Where a partition plan notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PartitionPlanNotice:
    """One partition plan notice, with what the planners need to act on it."""

    code: str
    title: str
    limit: int
    region: str
    owner_team: str
    category: str
    model_id: str
    starts_at: int
    weight: float
    channel: str
    amount: float
    status: PartitionPlanNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanNoticeStatus) -> bool:
        match self.status:
            case PartitionPlanNoticeStatus.IDLE:
                return next_ == PartitionPlanNoticeStatus.DRAINING
            case PartitionPlanNoticeStatus.WARMING:
                match next_:
                    case PartitionPlanNoticeStatus.STOPPED:
                        return True
                return False
            case PartitionPlanNoticeStatus.READY:
                return next_ == PartitionPlanNoticeStatus.STOPPED
            case PartitionPlanNoticeStatus.DRAINING:
                return next_ == PartitionPlanNoticeStatus.STOPPED
        return False

    def move_to(self, next_: PartitionPlanNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.starts_at) - self.weight, 2)

    def copy(self) -> PartitionPlanNotice:
        return PartitionPlanNotice(
            code=self.code,
            title=self.title,
            limit=self.limit,
            region=self.region,
            owner_team=self.owner_team,
            category=self.category,
            model_id=self.model_id,
            starts_at=self.starts_at,
            weight=self.weight,
            channel=self.channel,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_partition_plan_notice(code: str, title: str) -> PartitionPlanNotice:
    """Starts a partition plan notice in status idle."""
    return PartitionPlanNotice(
        code=code,
        title=title,
        limit=0,
        region="",
        owner_team="",
        category="",
        model_id="",
        starts_at=0,
        weight=0.0,
        channel="",
        amount=0.0,
        status=PartitionPlanNoticeStatus.IDLE,
    )


class PartitionPlanNoticeRule(Protocol):
    """A rule a partition plan notice must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanNotice) -> list[str]: ...


@dataclass
class PartitionPlanNoticeAmountRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanNotice) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanNoticeRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanNoticeCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanNoticeStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanNotice) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanNoticeValidator:
    """Runs every rule of a partition plan notice."""

    rules: list[PartitionPlanNoticeRule]

    def validate(self, item: PartitionPlanNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_notice_validator() -> PartitionPlanNoticeValidator:
    return PartitionPlanNoticeValidator(
        rules=[PartitionPlanNoticeAmountRangeRule(min=3.8, max=1278.4), PartitionPlanNoticeRequiredCodeRule(message="partition plan notice needs an entry"), PartitionPlanNoticeCodePrefixRule(prefix="REF"), PartitionPlanNoticeStartsAtRangeRule(min=32, max=120)],
    )


class PartitionPlanNoticeFactor(Protocol):
    """One step of the partition plan notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanNotice, value: float) -> float: ...


@dataclass
class RoundingPartitionPlanNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PartitionPlanNoticeWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: PartitionPlanNotice, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class FlaggedPartitionPlanNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPartitionPlanNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPartitionPlanNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PartitionPlanNoticeEngine:
    """Runs the partition plan notice steps in order and keeps a trace of each."""

    steps: list[PartitionPlanNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PartitionPlanNotice) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_partition_plan_notice_engine(flags: Registry) -> PartitionPlanNoticeEngine:
    return PartitionPlanNoticeEngine(
        steps=[RoundingPartitionPlanNoticeAdjuster(step=1.0), PartitionPlanNoticeWeightOffsetAdjuster(weight=1.04), FlaggedPartitionPlanNoticeAdjuster(flags=flags, flag="partition-plan-notice-manual", percent=5.5), TieredPartitionPlanNoticeAdjuster(bounds=[2209.0, 4354.0, 4887.0, 7880.0], rates=[0.95, 0.84, 1.08, 1.19]), CapPartitionPlanNoticeAdjuster(cap=42649.0)],
        trace=[],
        floor=2.0,
        ceiling=23164.5,
    )


@dataclass
class PartitionPlanNoticeReport:
    """Totals of partition plan notices by region."""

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


def build_partition_plan_notice_report(
    title: str,
    items: list[PartitionPlanNotice],
    clock: Clock,
) -> PartitionPlanNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_partition_plan_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def partition_plan_notice_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_partition_plan_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
