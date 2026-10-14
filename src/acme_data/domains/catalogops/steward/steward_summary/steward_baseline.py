"""Steward baselines: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardBaselineStatus(StrEnum):
    """Where a steward baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StewardBaseline:
    """A steward baseline. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    approved: bool
    channel: str
    grace_days: int
    threshold: float
    status: StewardBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StewardBaselineStatus) -> bool:
        match self.status:
            case StewardBaselineStatus.OPEN:
                match next_:
                    case StewardBaselineStatus.REOPENED:
                        return True
                return False
            case StewardBaselineStatus.IN_REVIEW:
                match next_:
                    case StewardBaselineStatus.ARCHIVED:
                        return True
                return False
            case StewardBaselineStatus.RESOLVED:
                return next_ == StewardBaselineStatus.REOPENED
            case StewardBaselineStatus.REOPENED:
                return next_ == StewardBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: StewardBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.grace_days) - self.threshold, 2)

    def copy(self) -> StewardBaseline:
        return StewardBaseline(
            code=self.code,
            label=self.label,
            summary=self.summary,
            approved=self.approved,
            channel=self.channel,
            grace_days=self.grace_days,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_steward_baseline(code: str, label: str) -> StewardBaseline:
    """Starts a steward baseline in status open."""
    return StewardBaseline(
        code=code,
        label=label,
        summary="",
        approved=False,
        channel="",
        grace_days=0,
        threshold=0.0,
        status=StewardBaselineStatus.OPEN,
    )


class StewardBaselineRule(Protocol):
    """A rule a steward baseline must pass. Check returns its problems, or none."""

    def check(self, item: StewardBaseline) -> list[str]: ...


@dataclass
class StewardBaselineApprovedGuardRule:
    limit: int

    def check(self, item: StewardBaseline) -> list[str]:
        if item.approved and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while approved"]
        return []


@dataclass
class StewardBaselineRequiredCodeRule:
    message: str

    def check(self, item: StewardBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardBaselineGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StewardBaseline) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class StewardBaselineLabelLengthRule:
    max_length: int

    def check(self, item: StewardBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardBaselineRequiredSummaryRule:
    message: str

    def check(self, item: StewardBaseline) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardBaselineChannelLengthRule:
    max_length: int

    def check(self, item: StewardBaseline) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardBaselineValidator:
    """Runs every rule of a steward baseline."""

    rules: list[StewardBaselineRule]

    def validate(self, item: StewardBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_baseline_validator() -> StewardBaselineValidator:
    return StewardBaselineValidator(
        rules=[StewardBaselineApprovedGuardRule(limit=255), StewardBaselineRequiredCodeRule(message="steward baseline needs this field"), StewardBaselineGraceDaysRangeRule(min=1000, max=86400), StewardBaselineLabelLengthRule(max_length=1000), StewardBaselineRequiredSummaryRule(message="steward baseline needs this field"), StewardBaselineChannelLengthRule(max_length=80)],
    )


class StewardBaselineFactor(Protocol):
    """One step of the steward baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardBaseline, value: float) -> float: ...


@dataclass
class TieredStewardBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelStewardBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: StewardBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStewardBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StewardBaselineGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: StewardBaseline, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class MinimumStewardBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStewardBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardBaselineEngine:
    """Runs the steward baseline steps in order and keeps a trace of each."""

    steps: list[StewardBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StewardBaseline) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_steward_baseline_engine() -> StewardBaselineEngine:
    return StewardBaselineEngine(
        steps=[TieredStewardBaselineAdjuster(bounds=[2163.0, 8985.0], rates=[1.05, 1.0]), ChannelStewardBaselineAdjuster(factors={"east": 0.73}), CapStewardBaselineAdjuster(cap=18378.0), StewardBaselineGraceDaysOffsetAdjuster(weight=1.34), MinimumStewardBaselineAdjuster(minimum=40.1), RoundingStewardBaselineAdjuster(step=0.05)],
        trace=[],
        floor=3.0,
        ceiling=58439.9,
    )


@dataclass
class StewardBaselineReport:
    """Totals of steward baselines by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_steward_baseline_report(title: str, items: list[StewardBaseline], clock: Clock) -> StewardBaselineReport:
    groups: dict[str, list[StewardBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StewardBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return StewardBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_steward_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75171.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75171.0:
            break
        spent += amount
        accepted += 1
    return accepted
