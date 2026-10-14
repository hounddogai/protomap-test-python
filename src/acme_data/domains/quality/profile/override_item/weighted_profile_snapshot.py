"""Weighted profile snapshots: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class WeightedProfileSnapshotStatus(StrEnum):
    """Where a weighted profile snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedProfileSnapshot:
    """One weighted profile snapshot, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    summary: str
    freshness_hours: int
    checksum: str
    active: bool
    channel: str
    approved: bool
    title: str
    status: WeightedProfileSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedProfileSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedProfileSnapshotStatus) -> bool:
        match self.status:
            case WeightedProfileSnapshotStatus.PLANNED:
                return next_ == WeightedProfileSnapshotStatus.SCHEDULED or next_ == WeightedProfileSnapshotStatus.CANCELLED
            case WeightedProfileSnapshotStatus.SCHEDULED:
                return next_ == WeightedProfileSnapshotStatus.COMPLETED
            case WeightedProfileSnapshotStatus.IN_PROGRESS:
                return next_ == WeightedProfileSnapshotStatus.COMPLETED
            case WeightedProfileSnapshotStatus.COMPLETED:
                match next_:
                    case WeightedProfileSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedProfileSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted profile snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> WeightedProfileSnapshot:
        return WeightedProfileSnapshot(
            code=self.code,
            label=self.label,
            description=self.description,
            summary=self.summary,
            freshness_hours=self.freshness_hours,
            checksum=self.checksum,
            active=self.active,
            channel=self.channel,
            approved=self.approved,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_profile_snapshot(code: str, label: str) -> WeightedProfileSnapshot:
    """Starts a weighted profile snapshot in status planned."""
    return WeightedProfileSnapshot(
        code=code,
        label=label,
        description="",
        summary="",
        freshness_hours=0,
        checksum="",
        active=False,
        channel="",
        approved=False,
        title="",
        status=WeightedProfileSnapshotStatus.PLANNED,
    )


class WeightedProfileSnapshotRule(Protocol):
    """A rule a weighted profile snapshot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedProfileSnapshot) -> list[str]: ...


@dataclass
class WeightedProfileSnapshotDescriptionLengthRule:
    max_length: int

    def check(self, item: WeightedProfileSnapshot) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedProfileSnapshotFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: WeightedProfileSnapshot) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class WeightedProfileSnapshotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: WeightedProfileSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class WeightedProfileSnapshotActiveGuardRule:
    limit: int

    def check(self, item: WeightedProfileSnapshot) -> list[str]:
        if item.active and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while active"]
        return []


@dataclass
class WeightedProfileSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: WeightedProfileSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedProfileSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: WeightedProfileSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedProfileSnapshotValidator:
    """Runs every rule of a weighted profile snapshot."""

    rules: list[WeightedProfileSnapshotRule]

    def validate(self, item: WeightedProfileSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedProfileSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedProfileSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_profile_snapshot_validator() -> WeightedProfileSnapshotValidator:
    return WeightedProfileSnapshotValidator(
        rules=[WeightedProfileSnapshotDescriptionLengthRule(max_length=86400), WeightedProfileSnapshotFreshnessHoursRangeRule(min=16, max=255), WeightedProfileSnapshotAllowedLabelRule(allowed=[]), WeightedProfileSnapshotActiveGuardRule(limit=1000), WeightedProfileSnapshotCodePrefixRule(prefix="REF"), WeightedProfileSnapshotLabelLengthRule(max_length=255)],
    )


class WeightedProfileSnapshotModifier(Protocol):
    """One step of the weighted profile snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedProfileSnapshot, value: float) -> float: ...


@dataclass
class CapWeightedProfileSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedProfileSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelWeightedProfileSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedProfileSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedProfileSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedProfileSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedProfileSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedProfileSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedProfileSnapshotFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: WeightedProfileSnapshot, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class WeightedProfileSnapshotEngine:
    """Runs the weighted profile snapshot steps in order and keeps a trace of each."""

    steps: list[WeightedProfileSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedProfileSnapshot) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WeightedProfileSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_profile_snapshot_engine(flags: Registry) -> WeightedProfileSnapshotEngine:
    return WeightedProfileSnapshotEngine(
        steps=[CapWeightedProfileSnapshotAdjuster(cap=1678.0), ChannelWeightedProfileSnapshotAdjuster(factors={"north": 1.13, "retail": 0.72, "south": 1.21}), PercentWeightedProfileSnapshotAdjuster(percent=-8.9), FlaggedWeightedProfileSnapshotAdjuster(flags=flags, flag="weighted-profile-snapshot-lenient", percent=-5.0), WeightedProfileSnapshotFreshnessHoursOffsetAdjuster(weight=0.1)],
        trace=[],
        floor=3.3,
        ceiling=36336.1,
    )


@dataclass
class WeightedProfileSnapshotView:
    """How screens and exports show a weighted profile snapshot."""

    code: str
    label: str
    description: str
    summary_text: str
    freshness_hours_text: str
    checksum: str
    active: str
    channel: str
    approved: str
    title: str
    status_label: str


def to_weighted_profile_snapshot_view(item: WeightedProfileSnapshot) -> WeightedProfileSnapshotView:
    return WeightedProfileSnapshotView(
        code=item.code,
        label=item.label,
        description=truncate(item.description, 80),
        summary_text=item.summary,
        freshness_hours_text=str(item.freshness_hours),
        checksum=item.checksum,
        active=f"{item.active}",
        channel=truncate(item.channel, 120),
        approved=f"{item.approved}",
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_profile_snapshot_views(items: list[WeightedProfileSnapshot]) -> list[WeightedProfileSnapshotView]:
    views: list[WeightedProfileSnapshotView] = []
    for item in items:
        views.append(to_weighted_profile_snapshot_view(item))
    return views


def sum_weighted_profile_snapshot_view(view: WeightedProfileSnapshotView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_freshness_hours)


def weighted_profile_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def weighted_profile_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_profile_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84932.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84932.0:
            break
        spent += amount
        accepted += 1
    return accepted
