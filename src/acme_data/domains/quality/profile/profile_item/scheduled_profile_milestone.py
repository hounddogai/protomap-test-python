"""Scheduled profile milestones: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledProfileMilestoneStatus(StrEnum):
    """Where a scheduled profile milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledProfileMilestone:
    """A scheduled profile milestone as the profile team keeps it."""

    code: str
    title: str
    amount: float
    ratio: float
    source: str
    timezone: str
    channel: str
    bytes_scanned: int
    grace_days: int
    status: ScheduledProfileMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledProfileMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledProfileMilestoneStatus) -> bool:
        match self.status:
            case ScheduledProfileMilestoneStatus.CREATED:
                return next_ == ScheduledProfileMilestoneStatus.PUBLISHED or next_ == ScheduledProfileMilestoneStatus.RETIRED
            case ScheduledProfileMilestoneStatus.VALIDATED:
                return next_ == ScheduledProfileMilestoneStatus.PUBLISHED or next_ == ScheduledProfileMilestoneStatus.RETIRED
            case ScheduledProfileMilestoneStatus.PUBLISHED:
                match next_:
                    case ScheduledProfileMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledProfileMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled profile milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(self.ratio + float(self.grace_days), 2)

    def copy(self) -> ScheduledProfileMilestone:
        return ScheduledProfileMilestone(
            code=self.code,
            title=self.title,
            amount=self.amount,
            ratio=self.ratio,
            source=self.source,
            timezone=self.timezone,
            channel=self.channel,
            bytes_scanned=self.bytes_scanned,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_profile_milestone(code: str, title: str) -> ScheduledProfileMilestone:
    """Starts a scheduled profile milestone in status created."""
    return ScheduledProfileMilestone(
        code=code,
        title=title,
        amount=0.0,
        ratio=0.0,
        source="",
        timezone="",
        channel="",
        bytes_scanned=0,
        grace_days=0,
        status=ScheduledProfileMilestoneStatus.CREATED,
    )


class ScheduledProfileMilestoneRule(Protocol):
    """A rule a scheduled profile milestone must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledProfileMilestone) -> list[str]: ...


@dataclass
class ScheduledProfileMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledProfileMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledProfileMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledProfileMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledProfileMilestoneBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledProfileMilestone) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ScheduledProfileMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ScheduledProfileMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledProfileMilestoneValidator:
    """Runs every rule of a scheduled profile milestone."""

    rules: list[ScheduledProfileMilestoneRule]

    def validate(self, item: ScheduledProfileMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledProfileMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledProfileMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_profile_milestone_validator() -> ScheduledProfileMilestoneValidator:
    return ScheduledProfileMilestoneValidator(
        rules=[ScheduledProfileMilestoneCodePrefixRule(prefix="ACM"), ScheduledProfileMilestoneTitleLengthRule(max_length=86400), ScheduledProfileMilestoneBytesScannedRangeRule(min=255, max=3600), ScheduledProfileMilestoneRequiredCodeRule(message="scheduled profile milestone needs a value")],
    )


class ScheduledProfileMilestoneAdjuster(Protocol):
    """One step of the scheduled profile milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledProfileMilestone, value: float) -> float: ...


@dataclass
class MinimumScheduledProfileMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledProfileMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledProfileMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledProfileMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduledProfileMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledProfileMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledProfileMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledProfileMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledProfileMilestoneEngine:
    """Runs the scheduled profile milestone steps in order and keeps a trace of each."""

    steps: list[ScheduledProfileMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledProfileMilestone) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledProfileMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_profile_milestone_engine(flags: Registry) -> ScheduledProfileMilestoneEngine:
    return ScheduledProfileMilestoneEngine(
        steps=[MinimumScheduledProfileMilestoneAdjuster(minimum=1.9), FlaggedScheduledProfileMilestoneAdjuster(flags=flags, flag="scheduled-profile-milestone-batched", percent=-3.0), PercentScheduledProfileMilestoneAdjuster(percent=-23.3), TieredScheduledProfileMilestoneAdjuster(bounds=[4249.0, 6841.0], rates=[0.99, 1.11])],
        trace=[],
        floor=2.7,
        ceiling=71738.9,
    )


@dataclass
class ScheduledProfileMilestoneView:
    """How screens and exports show a scheduled profile milestone."""

    code: str
    title: str
    amount: str
    ratio: str
    source: str
    timezone_text: str
    channel: str
    bytes_scanned: str
    grace_days: str
    status_label: str


def to_scheduled_profile_milestone_view(item: ScheduledProfileMilestone) -> ScheduledProfileMilestoneView:
    return ScheduledProfileMilestoneView(
        code=truncate(item.code, 120),
        title=item.title,
        amount=format(item.amount, ".2f"),
        ratio=format(item.ratio, ".2f"),
        source=truncate(item.source, 80),
        timezone_text=item.timezone,
        channel=item.channel,
        bytes_scanned=str(item.bytes_scanned),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_profile_milestone_views(
    items: list[ScheduledProfileMilestone],
) -> list[ScheduledProfileMilestoneView]:
    views: list[ScheduledProfileMilestoneView] = []
    for item in items:
        views.append(to_scheduled_profile_milestone_view(item))
    return views


def sum_scheduled_profile_milestone_view(view: ScheduledProfileMilestoneView) -> float:
    parsed_amount = float(view.amount)
    parsed_ratio = float(view.ratio)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_amount + parsed_ratio + float(parsed_bytes_scanned)


@dataclass
class ScheduledProfileMilestoneReport:
    """Totals of scheduled profile milestones by source."""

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


def build_scheduled_profile_milestone_report(
    title: str,
    items: list[ScheduledProfileMilestone],
    clock: Clock,
) -> ScheduledProfileMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledProfileMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_profile_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_scheduled_profile_milestone(score: float) -> str:
    """Names the band a scheduled profile milestone score falls in."""
    if score < 76.4:
        return "watch"
    if score < 99.8:
        return "low"
    return "ok"
