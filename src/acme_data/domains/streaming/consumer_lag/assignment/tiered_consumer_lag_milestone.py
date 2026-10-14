"""Tiered consumer lag milestones: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredConsumerLagMilestoneStatus(StrEnum):
    """Where a tiered consumer lag milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredConsumerLagMilestone:
    """A tiered consumer lag milestone. Its code is unique within a tenant."""

    code: str
    label: str
    weight: float
    grace_days: int
    rate: float
    phone: str
    row_count: int
    created_at: int
    checksum: str
    score: float
    external_ref: str
    status: TieredConsumerLagMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConsumerLagMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredConsumerLagMilestoneStatus) -> bool:
        match self.status:
            case TieredConsumerLagMilestoneStatus.NEW:
                match next_:
                    case TieredConsumerLagMilestoneStatus.DONE:
                        return True
                return False
            case TieredConsumerLagMilestoneStatus.QUEUED:
                match next_:
                    case TieredConsumerLagMilestoneStatus.RUNNING | TieredConsumerLagMilestoneStatus.FAILED:
                        return True
                return False
            case TieredConsumerLagMilestoneStatus.RUNNING:
                return next_ == TieredConsumerLagMilestoneStatus.DONE or next_ == TieredConsumerLagMilestoneStatus.FAILED
            case TieredConsumerLagMilestoneStatus.DONE:
                return next_ == TieredConsumerLagMilestoneStatus.FAILED
        return False

    def move_to(self, next_: TieredConsumerLagMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered consumer lag milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(self.weight - float(self.created_at), 2)

    def copy(self) -> TieredConsumerLagMilestone:
        return TieredConsumerLagMilestone(
            code=self.code,
            label=self.label,
            weight=self.weight,
            grace_days=self.grace_days,
            rate=self.rate,
            phone=self.phone,
            row_count=self.row_count,
            created_at=self.created_at,
            checksum=self.checksum,
            score=self.score,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_consumer_lag_milestone(code: str, label: str) -> TieredConsumerLagMilestone:
    """Starts a tiered consumer lag milestone in status new."""
    return TieredConsumerLagMilestone(
        code=code,
        label=label,
        weight=0.0,
        grace_days=0,
        rate=0.0,
        phone="",
        row_count=0,
        created_at=0,
        checksum="",
        score=0.0,
        external_ref="",
        status=TieredConsumerLagMilestoneStatus.NEW,
    )


class TieredConsumerLagMilestoneRule(Protocol):
    """A rule a tiered consumer lag milestone must pass. Check returns its problems, or none."""

    def check(self, item: TieredConsumerLagMilestone) -> list[str]: ...


@dataclass
class TieredConsumerLagMilestonePhoneLengthRule:
    max_length: int

    def check(self, item: TieredConsumerLagMilestone) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConsumerLagMilestoneAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TieredConsumerLagMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class TieredConsumerLagMilestoneGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredConsumerLagMilestone) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class TieredConsumerLagMilestoneValidator:
    """Runs every rule of a tiered consumer lag milestone."""

    rules: list[TieredConsumerLagMilestoneRule]

    def validate(self, item: TieredConsumerLagMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredConsumerLagMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConsumerLagMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_consumer_lag_milestone_validator() -> TieredConsumerLagMilestoneValidator:
    return TieredConsumerLagMilestoneValidator(
        rules=[TieredConsumerLagMilestonePhoneLengthRule(max_length=3600), TieredConsumerLagMilestoneAllowedLabelRule(allowed=["strict"]), TieredConsumerLagMilestoneGraceDaysRangeRule(min=16, max=64)],
    )


class TieredConsumerLagMilestoneFactor(Protocol):
    """One step of the tiered consumer lag milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredConsumerLagMilestone, value: float) -> float: ...


@dataclass
class MinimumTieredConsumerLagMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredConsumerLagMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredConsumerLagMilestoneGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: TieredConsumerLagMilestone, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CapTieredConsumerLagMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredConsumerLagMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredConsumerLagMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredConsumerLagMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelTieredConsumerLagMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredConsumerLagMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConsumerLagMilestoneEngine:
    """Runs the tiered consumer lag milestone steps in order and keeps a trace of each."""

    steps: list[TieredConsumerLagMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredConsumerLagMilestone) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredConsumerLagMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_consumer_lag_milestone_engine() -> TieredConsumerLagMilestoneEngine:
    return TieredConsumerLagMilestoneEngine(
        steps=[MinimumTieredConsumerLagMilestoneAdjuster(minimum=44.9), TieredConsumerLagMilestoneGraceDaysOffsetAdjuster(weight=1.09), CapTieredConsumerLagMilestoneAdjuster(cap=12844.0), PercentTieredConsumerLagMilestoneAdjuster(percent=24.8), LabelTieredConsumerLagMilestoneAdjuster(factors={"south": 1.36, "north": 1.11})],
        trace=[],
        floor=3.4,
        ceiling=71213.0,
    )


@dataclass
class TieredConsumerLagMilestoneView:
    """How screens and exports show a tiered consumer lag milestone."""

    code: str
    label_text: str
    weight: str
    grace_days_text: str
    rate: str
    phone: str
    row_count_text: str
    created_at_text: str
    checksum: str
    score: str
    external_ref_text: str
    status_label: str


def to_tiered_consumer_lag_milestone_view(item: TieredConsumerLagMilestone) -> TieredConsumerLagMilestoneView:
    return TieredConsumerLagMilestoneView(
        code=truncate(item.code, 120),
        label_text=item.label,
        weight=format(item.weight, ".2f"),
        grace_days_text=str(item.grace_days),
        rate=format(item.rate, ".2f"),
        phone=item.phone,
        row_count_text=str(item.row_count),
        created_at_text=str(item.created_at),
        checksum=item.checksum,
        score=format(item.score, ".2f"),
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_consumer_lag_milestone_views(
    items: list[TieredConsumerLagMilestone],
) -> list[TieredConsumerLagMilestoneView]:
    views: list[TieredConsumerLagMilestoneView] = []
    for item in items:
        views.append(to_tiered_consumer_lag_milestone_view(item))
    return views


def sum_tiered_consumer_lag_milestone_view(view: TieredConsumerLagMilestoneView) -> float:
    parsed_weight = float(view.weight)
    parsed_grace_days = int(view.grace_days_text)
    parsed_rate = float(view.rate)
    return parsed_weight + float(parsed_grace_days) + parsed_rate


@dataclass
class TieredConsumerLagMilestoneReport:
    """Totals of tiered consumer lag milestones by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_tiered_consumer_lag_milestone_report(
    title: str,
    items: list[TieredConsumerLagMilestone],
    clock: Clock,
) -> TieredConsumerLagMilestoneReport:
    groups: dict[str, list[TieredConsumerLagMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredConsumerLagMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return TieredConsumerLagMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tiered_consumer_lag_milestone_code(code: str) -> str:
    """Puts a tiered consumer lag milestone code in its canonical TCLM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCLM-"):
        return clean
    return f"TCLM-{clean.replace(' ', '-')}"


def tiered_consumer_lag_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tiered_consumer_lag_milestone(score: float) -> str:
    """Names the band a tiered consumer lag milestone score falls in."""
    if score < 29.0:
        return "ok"
    if score < 30.1:
        return "low"
    if score < 47.4:
        return "minimal"
    if score < 91.2:
        return "critical"
    return "medium"


def probe_tiered_consumer_lag_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-consumer-lag-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
