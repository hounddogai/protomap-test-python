"""Fallback join path baselines: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackJoinPathBaselineStatus(StrEnum):
    """Where a fallback join path baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackJoinPathBaseline:
    """One fallback join path baseline, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    channel: str
    summary: str
    status: FallbackJoinPathBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackJoinPathBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackJoinPathBaselineStatus) -> bool:
        match self.status:
            case FallbackJoinPathBaselineStatus.REQUESTED:
                match next_:
                    case FallbackJoinPathBaselineStatus.GRANTED | FallbackJoinPathBaselineStatus.EXPIRED:
                        return True
                return False
            case FallbackJoinPathBaselineStatus.GRANTED:
                match next_:
                    case FallbackJoinPathBaselineStatus.EXPIRED:
                        return True
                return False
            case FallbackJoinPathBaselineStatus.REVOKED:
                match next_:
                    case FallbackJoinPathBaselineStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackJoinPathBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback join path baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> FallbackJoinPathBaseline:
        return FallbackJoinPathBaseline(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            channel=self.channel,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_join_path_baseline(code: str, label: str) -> FallbackJoinPathBaseline:
    """Starts a fallback join path baseline in status requested."""
    return FallbackJoinPathBaseline(
        code=code,
        label=label,
        floor_value=0.0,
        channel="",
        summary="",
        status=FallbackJoinPathBaselineStatus.REQUESTED,
    )


class FallbackJoinPathBaselineRule(Protocol):
    """A rule a fallback join path baseline must pass. Check returns its problems, or none."""

    def check(self, item: FallbackJoinPathBaseline) -> list[str]: ...


@dataclass
class FallbackJoinPathBaselineChannelLengthRule:
    max_length: int

    def check(self, item: FallbackJoinPathBaseline) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackJoinPathBaselineRequiredCodeRule:
    message: str

    def check(self, item: FallbackJoinPathBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackJoinPathBaselineRequiredChannelRule:
    message: str

    def check(self, item: FallbackJoinPathBaseline) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackJoinPathBaselineSummaryLengthRule:
    max_length: int

    def check(self, item: FallbackJoinPathBaseline) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackJoinPathBaselineRequiredSummaryRule:
    message: str

    def check(self, item: FallbackJoinPathBaseline) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackJoinPathBaselineValidator:
    """Runs every rule of a fallback join path baseline."""

    rules: list[FallbackJoinPathBaselineRule]

    def validate(self, item: FallbackJoinPathBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackJoinPathBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackJoinPathBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_join_path_baseline_validator() -> FallbackJoinPathBaselineValidator:
    return FallbackJoinPathBaselineValidator(
        rules=[FallbackJoinPathBaselineChannelLengthRule(max_length=64), FallbackJoinPathBaselineRequiredCodeRule(message="fallback join path baseline needs a value"), FallbackJoinPathBaselineRequiredChannelRule(message="fallback join path baseline needs this field"), FallbackJoinPathBaselineSummaryLengthRule(max_length=1000), FallbackJoinPathBaselineRequiredSummaryRule(message="fallback join path baseline needs an entry")],
    )


class FallbackJoinPathBaselineModifier(Protocol):
    """One step of the fallback join path baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackJoinPathBaseline, value: float) -> float: ...


@dataclass
class FallbackJoinPathBaselineFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: FallbackJoinPathBaseline, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class ChannelFallbackJoinPathBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: FallbackJoinPathBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapFallbackJoinPathBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackJoinPathBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackJoinPathBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackJoinPathBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackJoinPathBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackJoinPathBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackJoinPathBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackJoinPathBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackJoinPathBaselineEngine:
    """Runs the fallback join path baseline steps in order and keeps a trace of each."""

    steps: list[FallbackJoinPathBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackJoinPathBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackJoinPathBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_join_path_baseline_engine(flags: Registry) -> FallbackJoinPathBaselineEngine:
    return FallbackJoinPathBaselineEngine(
        steps=[FallbackJoinPathBaselineFloorValueOffsetAdjuster(weight=0.26), ChannelFallbackJoinPathBaselineAdjuster(factors={"south": 0.72, "online": 0.88, "central": 0.77}), CapFallbackJoinPathBaselineAdjuster(cap=31740.0), MinimumFallbackJoinPathBaselineAdjuster(minimum=8.7), FlaggedFallbackJoinPathBaselineAdjuster(flags=flags, flag="fallback-join-path-baseline-fallback", percent=-8.9), RoundingFallbackJoinPathBaselineAdjuster(step=1.0)],
        trace=[],
        floor=2.4,
        ceiling=75630.6,
    )


@dataclass
class FallbackJoinPathBaselineView:
    """How screens and exports show a fallback join path baseline."""

    code: str
    label: str
    floor_value: str
    channel: str
    summary: str
    status_label: str


def to_fallback_join_path_baseline_view(item: FallbackJoinPathBaseline) -> FallbackJoinPathBaselineView:
    return FallbackJoinPathBaselineView(
        code=item.code,
        label=item.label,
        floor_value=format(item.floor_value, ".2f"),
        channel=item.channel,
        summary=truncate(item.summary, 40),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_join_path_baseline_views(
    items: list[FallbackJoinPathBaseline],
) -> list[FallbackJoinPathBaselineView]:
    views: list[FallbackJoinPathBaselineView] = []
    for item in items:
        views.append(to_fallback_join_path_baseline_view(item))
    return views


def sum_fallback_join_path_baseline_view(view: FallbackJoinPathBaselineView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class FallbackJoinPathBaselineReport:
    """Totals of fallback join path baselines by channel."""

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


def build_fallback_join_path_baseline_report(
    title: str,
    items: list[FallbackJoinPathBaseline],
    clock: Clock,
) -> FallbackJoinPathBaselineReport:
    groups: dict[str, list[FallbackJoinPathBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackJoinPathBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FallbackJoinPathBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_join_path_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_fallback_join_path_baseline(score: float) -> str:
    """Names the band a fallback join path baseline score falls in."""
    if score < 31.0:
        return "low"
    if score < 50.2:
        return "ok"
    if score < 62.5:
        return "high"
    if score < 85.2:
        return "critical"
    return "elevated"


def fallback_join_path_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_join_path_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
