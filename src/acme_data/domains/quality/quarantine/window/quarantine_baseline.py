"""Quarantine baselines: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineBaselineStatus(StrEnum):
    """Where a quarantine baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineBaseline:
    """A quarantine baseline as the quarantine team keeps it."""

    code: str
    title: str
    label: str
    owner_team: str
    grace_days: int
    status: QuarantineBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineBaselineStatus) -> bool:
        match self.status:
            case QuarantineBaselineStatus.PLANNED:
                match next_:
                    case QuarantineBaselineStatus.COMPLETED:
                        return True
                return False
            case QuarantineBaselineStatus.SCHEDULED:
                match next_:
                    case QuarantineBaselineStatus.IN_PROGRESS:
                        return True
                return False
            case QuarantineBaselineStatus.IN_PROGRESS:
                return next_ == QuarantineBaselineStatus.CANCELLED
            case QuarantineBaselineStatus.COMPLETED:
                match next_:
                    case QuarantineBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'quarantine baseline'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> QuarantineBaseline:
        return QuarantineBaseline(
            code=self.code,
            title=self.title,
            label=self.label,
            owner_team=self.owner_team,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_quarantine_baseline(code: str, title: str) -> QuarantineBaseline:
    """Starts a quarantine baseline in status planned."""
    return QuarantineBaseline(
        code=code,
        title=title,
        label="",
        owner_team="",
        grace_days=0,
        status=QuarantineBaselineStatus.PLANNED,
    )


class QuarantineBaselineRule(Protocol):
    """A rule a quarantine baseline must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineBaseline) -> list[str]: ...


@dataclass
class QuarantineBaselineOwnerTeamLengthRule:
    max_length: int

    def check(self, item: QuarantineBaseline) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineBaselineLabelLengthRule:
    max_length: int

    def check(self, item: QuarantineBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineBaselineCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineBaselineRequiredLabelRule:
    message: str

    def check(self, item: QuarantineBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineBaselineTitleLengthRule:
    max_length: int

    def check(self, item: QuarantineBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineBaselineValidator:
    """Runs every rule of a quarantine baseline."""

    rules: list[QuarantineBaselineRule]

    def validate(self, item: QuarantineBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_baseline_validator() -> QuarantineBaselineValidator:
    return QuarantineBaselineValidator(
        rules=[QuarantineBaselineOwnerTeamLengthRule(max_length=3600), QuarantineBaselineLabelLengthRule(max_length=120), QuarantineBaselineCodeLengthRule(max_length=255), QuarantineBaselineRequiredLabelRule(message="quarantine baseline needs an entry"), QuarantineBaselineTitleLengthRule(max_length=255)],
    )


class QuarantineBaselineAdjuster(Protocol):
    """One step of the quarantine baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineBaseline, value: float) -> float: ...


@dataclass
class RoundingQuarantineBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredQuarantineBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedQuarantineBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQuarantineBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QuarantineBaselineGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: QuarantineBaseline, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class QuarantineBaselineEngine:
    """Runs the quarantine baseline steps in order and keeps a trace of each."""

    steps: list[QuarantineBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QuarantineBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_quarantine_baseline_engine(flags: Registry) -> QuarantineBaselineEngine:
    return QuarantineBaselineEngine(
        steps=[RoundingQuarantineBaselineAdjuster(step=0.5), TieredQuarantineBaselineAdjuster(bounds=[4470.0, 8846.0, 9764.0], rates=[0.94, 1.19, 1.1]), FlaggedQuarantineBaselineAdjuster(flags=flags, flag="quarantine-baseline-adaptive", percent=-1.9), CapQuarantineBaselineAdjuster(cap=44293.0), QuarantineBaselineGraceDaysOffsetAdjuster(weight=1.14)],
        trace=[],
        floor=2.0,
        ceiling=8358.9,
    )


@dataclass
class QuarantineBaselineView:
    """How screens and exports show a quarantine baseline."""

    code: str
    title: str
    label: str
    owner_team: str
    grace_days: str
    status_label: str


def to_quarantine_baseline_view(item: QuarantineBaseline) -> QuarantineBaselineView:
    return QuarantineBaselineView(
        code=truncate(item.code, 64),
        title=item.title,
        label=truncate(item.label, 64),
        owner_team=truncate(item.owner_team, 80),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_baseline_views(items: list[QuarantineBaseline]) -> list[QuarantineBaselineView]:
    views: list[QuarantineBaselineView] = []
    for item in items:
        views.append(to_quarantine_baseline_view(item))
    return views


def sum_quarantine_baseline_view(view: QuarantineBaselineView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class QuarantineBaselineReport:
    """Totals of quarantine baselines by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_quarantine_baseline_report(
    title: str,
    items: list[QuarantineBaseline],
    clock: Clock,
) -> QuarantineBaselineReport:
    groups: dict[str, list[QuarantineBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return QuarantineBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_quarantine_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_quarantine_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_quarantine_baseline(score: float) -> str:
    """Names the band a quarantine baseline score falls in."""
    if score < 49.7:
        return "high"
    if score < 61.6:
        return "medium"
    return "elevated"
