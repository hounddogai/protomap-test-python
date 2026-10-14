"""Manual retention milestones: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualRetentionMilestoneStatus(StrEnum):
    """Where a manual retention milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualRetentionMilestone:
    """A manual retention milestone. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    maximum: float
    owner_id: str
    owner_team: str
    batch_size: int
    label: str
    weight: float
    country: str
    status: ManualRetentionMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRetentionMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualRetentionMilestoneStatus) -> bool:
        match self.status:
            case ManualRetentionMilestoneStatus.PLANNED:
                return next_ == ManualRetentionMilestoneStatus.IN_PROGRESS
            case ManualRetentionMilestoneStatus.SCHEDULED:
                return next_ == ManualRetentionMilestoneStatus.COMPLETED or next_ == ManualRetentionMilestoneStatus.CANCELLED
            case ManualRetentionMilestoneStatus.IN_PROGRESS:
                match next_:
                    case ManualRetentionMilestoneStatus.COMPLETED | ManualRetentionMilestoneStatus.CANCELLED:
                        return True
                return False
            case ManualRetentionMilestoneStatus.COMPLETED:
                return next_ == ManualRetentionMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: ManualRetentionMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual retention milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(self.weight - float(self.batch_size), 2)

    def copy(self) -> ManualRetentionMilestone:
        return ManualRetentionMilestone(
            code=self.code,
            title=self.title,
            channel=self.channel,
            maximum=self.maximum,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            label=self.label,
            weight=self.weight,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_retention_milestone(code: str, title: str) -> ManualRetentionMilestone:
    """Starts a manual retention milestone in status planned."""
    return ManualRetentionMilestone(
        code=code,
        title=title,
        channel="",
        maximum=0.0,
        owner_id="",
        owner_team="",
        batch_size=0,
        label="",
        weight=0.0,
        country="",
        status=ManualRetentionMilestoneStatus.PLANNED,
    )


class ManualRetentionMilestoneRule(Protocol):
    """A rule a manual retention milestone must pass. Check returns its problems, or none."""

    def check(self, item: ManualRetentionMilestone) -> list[str]: ...


@dataclass
class ManualRetentionMilestoneRequiredTitleRule:
    message: str

    def check(self, item: ManualRetentionMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRetentionMilestoneMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ManualRetentionMilestone) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ManualRetentionMilestoneChannelLengthRule:
    max_length: int

    def check(self, item: ManualRetentionMilestone) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRetentionMilestoneOwnerIdLengthRule:
    max_length: int

    def check(self, item: ManualRetentionMilestone) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRetentionMilestoneValidator:
    """Runs every rule of a manual retention milestone."""

    rules: list[ManualRetentionMilestoneRule]

    def validate(self, item: ManualRetentionMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRetentionMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRetentionMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_retention_milestone_validator() -> ManualRetentionMilestoneValidator:
    return ManualRetentionMilestoneValidator(
        rules=[ManualRetentionMilestoneRequiredTitleRule(message="manual retention milestone needs an entry"), ManualRetentionMilestoneMaximumRangeRule(min=3.5, max=3724.1), ManualRetentionMilestoneChannelLengthRule(max_length=255), ManualRetentionMilestoneOwnerIdLengthRule(max_length=3600)],
    )


class ManualRetentionMilestoneModifier(Protocol):
    """One step of the manual retention milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRetentionMilestone, value: float) -> float: ...


@dataclass
class RoundingManualRetentionMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRetentionMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualRetentionMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualRetentionMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualRetentionMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRetentionMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelManualRetentionMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ManualRetentionMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualRetentionMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualRetentionMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualRetentionMilestoneEngine:
    """Runs the manual retention milestone steps in order and keeps a trace of each."""

    steps: list[ManualRetentionMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualRetentionMilestone) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRetentionMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_retention_milestone_engine(flags: Registry) -> ManualRetentionMilestoneEngine:
    return ManualRetentionMilestoneEngine(
        steps=[RoundingManualRetentionMilestoneAdjuster(step=0.1), CapManualRetentionMilestoneAdjuster(cap=13392.0), FlaggedManualRetentionMilestoneAdjuster(flags=flags, flag="manual-retention-milestone-seasonal", percent=6.0), ChannelManualRetentionMilestoneAdjuster(factors={"online": 0.99, "west": 1.27, "north": 1.02}), MinimumManualRetentionMilestoneAdjuster(minimum=9.8)],
        trace=[],
        floor=0.6,
        ceiling=74000.4,
    )


@dataclass
class ManualRetentionMilestoneView:
    """How screens and exports show a manual retention milestone."""

    code: str
    title: str
    channel: str
    maximum: str
    owner_id_text: str
    owner_team: str
    batch_size_text: str
    label: str
    weight_text: str
    country: str
    status_label: str


def to_manual_retention_milestone_view(item: ManualRetentionMilestone) -> ManualRetentionMilestoneView:
    return ManualRetentionMilestoneView(
        code=item.code,
        title=item.title,
        channel=item.channel,
        maximum=format(item.maximum, ".2f"),
        owner_id_text=item.owner_id,
        owner_team=item.owner_team,
        batch_size_text=str(item.batch_size),
        label=item.label,
        weight_text=format(item.weight, ".2f"),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_manual_retention_milestone_views(
    items: list[ManualRetentionMilestone],
) -> list[ManualRetentionMilestoneView]:
    views: list[ManualRetentionMilestoneView] = []
    for item in items:
        views.append(to_manual_retention_milestone_view(item))
    return views


def sum_manual_retention_milestone_view(view: ManualRetentionMilestoneView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_batch_size = int(view.batch_size_text)
    parsed_weight = float(view.weight_text)
    return parsed_maximum + float(parsed_batch_size) + parsed_weight


@dataclass
class ManualRetentionMilestoneReport:
    """Totals of manual retention milestones by channel."""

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


def build_manual_retention_milestone_report(
    title: str,
    items: list[ManualRetentionMilestone],
    clock: Clock,
) -> ManualRetentionMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualRetentionMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_retention_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_retention_milestone_code(code: str) -> str:
    """Puts a manual retention milestone code in its canonical MRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRM-"):
        return clean
    return f"MRM-{clean.replace(' ', '-')}"


def manual_retention_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64402.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64402.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_retention_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
