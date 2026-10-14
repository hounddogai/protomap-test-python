"""Regional throttle cycles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalThrottleCycleStatus(StrEnum):
    """Where a regional throttle cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalThrottleCycle:
    """A regional throttle cycle. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    priority: int
    sample_rate: float
    archived: bool
    watermark: int
    reviewer: str
    retries: int
    discount: float
    checksum: str
    status: RegionalThrottleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalThrottleCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalThrottleCycleStatus) -> bool:
        match self.status:
            case RegionalThrottleCycleStatus.PLANNED:
                match next_:
                    case RegionalThrottleCycleStatus.SCHEDULED | RegionalThrottleCycleStatus.COMPLETED:
                        return True
                return False
            case RegionalThrottleCycleStatus.SCHEDULED:
                return next_ == RegionalThrottleCycleStatus.IN_PROGRESS
            case RegionalThrottleCycleStatus.IN_PROGRESS:
                return next_ == RegionalThrottleCycleStatus.COMPLETED
            case RegionalThrottleCycleStatus.COMPLETED:
                return next_ == RegionalThrottleCycleStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalThrottleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional throttle cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional throttle cycle'} {self.code}"

    def net_value(self) -> float:
        return round(self.discount * self.floor_value, 2)

    def copy(self) -> RegionalThrottleCycle:
        return RegionalThrottleCycle(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            priority=self.priority,
            sample_rate=self.sample_rate,
            archived=self.archived,
            watermark=self.watermark,
            reviewer=self.reviewer,
            retries=self.retries,
            discount=self.discount,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_throttle_cycle(code: str, title: str) -> RegionalThrottleCycle:
    """Starts a regional throttle cycle in status planned."""
    return RegionalThrottleCycle(
        code=code,
        title=title,
        floor_value=0.0,
        priority=0,
        sample_rate=0.0,
        archived=False,
        watermark=0,
        reviewer="",
        retries=0,
        discount=0.0,
        checksum="",
        status=RegionalThrottleCycleStatus.PLANNED,
    )


class RegionalThrottleCycleRule(Protocol):
    """A rule a regional throttle cycle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalThrottleCycle) -> list[str]: ...


@dataclass
class RegionalThrottleCycleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RegionalThrottleCycle) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class RegionalThrottleCycleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalThrottleCycle) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class RegionalThrottleCycleRequiredTitleRule:
    message: str

    def check(self, item: RegionalThrottleCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalThrottleCycleTitleLengthRule:
    max_length: int

    def check(self, item: RegionalThrottleCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalThrottleCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalThrottleCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class RegionalThrottleCycleArchivedGuardRule:
    limit: float

    def check(self, item: RegionalThrottleCycle) -> list[str]:
        if item.archived and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalThrottleCycleValidator:
    """Runs every rule of a regional throttle cycle."""

    rules: list[RegionalThrottleCycleRule]

    def validate(self, item: RegionalThrottleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalThrottleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalThrottleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_throttle_cycle_validator() -> RegionalThrottleCycleValidator:
    return RegionalThrottleCycleValidator(
        rules=[RegionalThrottleCycleFloorValueRangeRule(min=5.9, max=4283.0), RegionalThrottleCycleSampleRateRangeRule(min=2.3, max=2148.5), RegionalThrottleCycleRequiredTitleRule(message="regional throttle cycle needs an entry"), RegionalThrottleCycleTitleLengthRule(max_length=120), RegionalThrottleCycleAllowedCodeRule(allowed=["global"]), RegionalThrottleCycleArchivedGuardRule(limit=8.3)],
    )


class RegionalThrottleCycleFactor(Protocol):
    """One step of the regional throttle cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalThrottleCycle, value: float) -> float: ...


@dataclass
class CapRegionalThrottleCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalThrottleCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleRegionalThrottleCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalThrottleCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalThrottleCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalThrottleCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalThrottleCycleEngine:
    """Runs the regional throttle cycle steps in order and keeps a trace of each."""

    steps: list[RegionalThrottleCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalThrottleCycle) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalThrottleCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_throttle_cycle_engine(flags: Registry) -> RegionalThrottleCycleEngine:
    return RegionalThrottleCycleEngine(
        steps=[CapRegionalThrottleCycleAdjuster(cap=2394.0), TitleRegionalThrottleCycleAdjuster(factors={"central": 1.36, "retail": 1.16, "east": 0.8}), FlaggedRegionalThrottleCycleAdjuster(flags=flags, flag="regional-throttle-cycle-primary", percent=-4.3)],
        trace=[],
        floor=2.6,
        ceiling=87857.7,
    )


@dataclass
class RegionalThrottleCycleView:
    """How screens and exports show a regional throttle cycle."""

    code_text: str
    title: str
    floor_value: str
    priority: str
    sample_rate: str
    archived: str
    watermark_text: str
    reviewer: str
    retries: str
    discount: str
    checksum: str
    status_label: str


def to_regional_throttle_cycle_view(item: RegionalThrottleCycle) -> RegionalThrottleCycleView:
    return RegionalThrottleCycleView(
        code_text=truncate(item.code, 120),
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        priority=str(item.priority),
        sample_rate=format(item.sample_rate, ".2f"),
        archived=f"{item.archived}",
        watermark_text=str(item.watermark),
        reviewer=item.reviewer,
        retries=str(item.retries),
        discount=format(item.discount, ".2f"),
        checksum=truncate(item.checksum, 120),
        status_label=f"{item.status}".upper(),
    )


def to_regional_throttle_cycle_views(items: list[RegionalThrottleCycle]) -> list[RegionalThrottleCycleView]:
    views: list[RegionalThrottleCycleView] = []
    for item in items:
        views.append(to_regional_throttle_cycle_view(item))
    return views


def sum_regional_throttle_cycle_view(view: RegionalThrottleCycleView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_priority = int(view.priority)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_floor_value + float(parsed_priority) + parsed_sample_rate


@dataclass
class RegionalThrottleCycleReport:
    """Totals of regional throttle cycles by title."""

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


def build_regional_throttle_cycle_report(
    title: str,
    items: list[RegionalThrottleCycle],
    clock: Clock,
) -> RegionalThrottleCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalThrottleCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_throttle_cycle_code(code: str) -> str:
    """Puts a regional throttle cycle code in its canonical RTC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTC-"):
        return clean
    return f"RTC-{clean.replace(' ', '-')}"


def regional_throttle_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
