"""Capped check run preferences: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedCheckRunPreferenceStatus(StrEnum):
    """Where a capped check run preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedCheckRunPreference:
    """The record of a capped check run preference and its current status."""

    code: str
    label: str
    title: str
    segment: str
    dataset_id: str
    floor_value: float
    partition: str
    status: CappedCheckRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCheckRunPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedCheckRunPreferenceStatus) -> bool:
        match self.status:
            case CappedCheckRunPreferenceStatus.PLANNED:
                match next_:
                    case CappedCheckRunPreferenceStatus.SCHEDULED | CappedCheckRunPreferenceStatus.COMPLETED:
                        return True
                return False
            case CappedCheckRunPreferenceStatus.SCHEDULED:
                return next_ == CappedCheckRunPreferenceStatus.COMPLETED or next_ == CappedCheckRunPreferenceStatus.CANCELLED
            case CappedCheckRunPreferenceStatus.IN_PROGRESS:
                match next_:
                    case CappedCheckRunPreferenceStatus.COMPLETED:
                        return True
                return False
            case CappedCheckRunPreferenceStatus.COMPLETED:
                return next_ == CappedCheckRunPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: CappedCheckRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped check run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped check run preference'} {self.code}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> CappedCheckRunPreference:
        return CappedCheckRunPreference(
            code=self.code,
            label=self.label,
            title=self.title,
            segment=self.segment,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_check_run_preference(code: str, label: str) -> CappedCheckRunPreference:
    """Starts a capped check run preference in status planned."""
    return CappedCheckRunPreference(
        code=code,
        label=label,
        title="",
        segment="",
        dataset_id="",
        floor_value=0.0,
        partition="",
        status=CappedCheckRunPreferenceStatus.PLANNED,
    )


class CappedCheckRunPreferenceRule(Protocol):
    """A rule a capped check run preference must pass. Check returns its problems, or none."""

    def check(self, item: CappedCheckRunPreference) -> list[str]: ...


@dataclass
class CappedCheckRunPreferenceRequiredCodeRule:
    message: str

    def check(self, item: CappedCheckRunPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCheckRunPreferenceRequiredTitleRule:
    message: str

    def check(self, item: CappedCheckRunPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCheckRunPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunPreferenceValidator:
    """Runs every rule of a capped check run preference."""

    rules: list[CappedCheckRunPreferenceRule]

    def validate(self, item: CappedCheckRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCheckRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCheckRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_check_run_preference_validator() -> CappedCheckRunPreferenceValidator:
    return CappedCheckRunPreferenceValidator(
        rules=[CappedCheckRunPreferenceRequiredCodeRule(message="capped check run preference needs an entry"), CappedCheckRunPreferenceRequiredTitleRule(message="capped check run preference needs an entry"), CappedCheckRunPreferenceTitleLengthRule(max_length=16)],
    )


class CappedCheckRunPreferenceModifier(Protocol):
    """One step of the capped check run preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCheckRunPreference, value: float) -> float: ...


@dataclass
class PercentCappedCheckRunPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCheckRunPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentCappedCheckRunPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: CappedCheckRunPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedCheckRunPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCheckRunPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedCheckRunPreferenceEngine:
    """Runs the capped check run preference steps in order and keeps a trace of each."""

    steps: list[CappedCheckRunPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedCheckRunPreference) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCheckRunPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_check_run_preference_engine() -> CappedCheckRunPreferenceEngine:
    return CappedCheckRunPreferenceEngine(
        steps=[PercentCappedCheckRunPreferenceAdjuster(percent=-7.5), SegmentCappedCheckRunPreferenceAdjuster(factors={"retail": 1.36}), RoundingCappedCheckRunPreferenceAdjuster(step=1.0)],
        trace=[],
        floor=4.0,
        ceiling=69417.9,
    )


@dataclass
class CappedCheckRunPreferenceView:
    """How screens and exports show a capped check run preference."""

    code: str
    label: str
    title: str
    segment: str
    dataset_id: str
    floor_value: str
    partition: str
    status_label: str


def to_capped_check_run_preference_view(item: CappedCheckRunPreference) -> CappedCheckRunPreferenceView:
    return CappedCheckRunPreferenceView(
        code=truncate(item.code, 64),
        label=item.label,
        title=item.title,
        segment=item.segment,
        dataset_id=item.dataset_id,
        floor_value=format(item.floor_value, ".2f"),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_capped_check_run_preference_views(
    items: list[CappedCheckRunPreference],
) -> list[CappedCheckRunPreferenceView]:
    views: list[CappedCheckRunPreferenceView] = []
    for item in items:
        views.append(to_capped_check_run_preference_view(item))
    return views


def sum_capped_check_run_preference_view(view: CappedCheckRunPreferenceView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class CappedCheckRunPreferenceReport:
    """Totals of capped check run preferences by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_capped_check_run_preference_report(
    title: str,
    items: list[CappedCheckRunPreference],
    clock: Clock,
) -> CappedCheckRunPreferenceReport:
    groups: dict[str, list[CappedCheckRunPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCheckRunPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CappedCheckRunPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_capped_check_run_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-check-run-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_check_run_preference_code(code: str) -> str:
    """Puts a capped check run preference code in its canonical CCRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCRP-"):
        return clean
    return f"CCRP-{clean.replace(' ', '-')}"
