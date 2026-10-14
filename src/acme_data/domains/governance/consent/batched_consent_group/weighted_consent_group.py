"""Weighted consent groups: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedConsentGroupStatus(StrEnum):
    """Where a weighted consent group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedConsentGroup:
    """A weighted consent group. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    owner_id: str
    model_id: str
    retries: int
    bytes_scanned: int
    duration_minutes: int
    partition: str
    status: WeightedConsentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsentGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsentGroupStatus) -> bool:
        match self.status:
            case WeightedConsentGroupStatus.PLANNED:
                return next_ == WeightedConsentGroupStatus.SCHEDULED
            case WeightedConsentGroupStatus.SCHEDULED:
                match next_:
                    case WeightedConsentGroupStatus.COMPLETED:
                        return True
                return False
            case WeightedConsentGroupStatus.IN_PROGRESS:
                match next_:
                    case WeightedConsentGroupStatus.COMPLETED | WeightedConsentGroupStatus.CANCELLED:
                        return True
                return False
            case WeightedConsentGroupStatus.COMPLETED:
                return next_ == WeightedConsentGroupStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedConsentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consent group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted consent group'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) + float(self.retries), 2)

    def copy(self) -> WeightedConsentGroup:
        return WeightedConsentGroup(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            owner_id=self.owner_id,
            model_id=self.model_id,
            retries=self.retries,
            bytes_scanned=self.bytes_scanned,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_consent_group(code: str, title: str) -> WeightedConsentGroup:
    """Starts a weighted consent group in status planned."""
    return WeightedConsentGroup(
        code=code,
        title=title,
        null_ratio=0.0,
        owner_id="",
        model_id="",
        retries=0,
        bytes_scanned=0,
        duration_minutes=0,
        partition="",
        status=WeightedConsentGroupStatus.PLANNED,
    )


class WeightedConsentGroupRule(Protocol):
    """A rule a weighted consent group must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsentGroup) -> list[str]: ...


@dataclass
class WeightedConsentGroupDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConsentGroup) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConsentGroupRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConsentGroup) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConsentGroupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConsentGroup) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class WeightedConsentGroupCodePrefixRule:
    prefix: str

    def check(self, item: WeightedConsentGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedConsentGroupRequiredCodeRule:
    message: str

    def check(self, item: WeightedConsentGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsentGroupValidator:
    """Runs every rule of a weighted consent group."""

    rules: list[WeightedConsentGroupRule]

    def validate(self, item: WeightedConsentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConsentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consent_group_validator() -> WeightedConsentGroupValidator:
    return WeightedConsentGroupValidator(
        rules=[WeightedConsentGroupDurationMinutesRangeRule(min=32, max=255), WeightedConsentGroupRetriesRangeRule(min=32, max=1000), WeightedConsentGroupBytesScannedRangeRule(min=32, max=1000), WeightedConsentGroupCodePrefixRule(prefix="REF"), WeightedConsentGroupRequiredCodeRule(message="weighted consent group needs this field")],
    )


class WeightedConsentGroupModifier(Protocol):
    """One step of the weighted consent group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsentGroup, value: float) -> float: ...


@dataclass
class CapWeightedConsentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedConsentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleWeightedConsentGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedConsentGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedConsentGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConsentGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedConsentGroupDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: WeightedConsentGroup, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class WeightedConsentGroupEngine:
    """Runs the weighted consent group steps in order and keeps a trace of each."""

    steps: list[WeightedConsentGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedConsentGroup) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedConsentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_consent_group_engine() -> WeightedConsentGroupEngine:
    return WeightedConsentGroupEngine(
        steps=[CapWeightedConsentGroupAdjuster(cap=717.0), TitleWeightedConsentGroupAdjuster(factors={"east": 1.15, "online": 1.22}), MinimumWeightedConsentGroupAdjuster(minimum=18.1), WeightedConsentGroupDurationMinutesOffsetAdjuster(weight=0.43)],
        trace=[],
        floor=2.7,
        ceiling=94918.8,
    )


@dataclass
class WeightedConsentGroupReport:
    """Totals of weighted consent groups by title."""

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


def build_weighted_consent_group_report(
    title: str,
    items: list[WeightedConsentGroup],
    clock: Clock,
) -> WeightedConsentGroupReport:
    groups: dict[str, list[WeightedConsentGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedConsentGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return WeightedConsentGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_consent_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_consent_group_code(code: str) -> str:
    """Puts a weighted consent group code in its canonical WCG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCG-"):
        return clean
    return f"WCG-{clean.replace(' ', '-')}"
