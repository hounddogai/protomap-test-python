"""Weighted schema drafts: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedSchemaDraftStatus(StrEnum):
    """Where a weighted schema draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedSchemaDraft:
    """One weighted schema draft, with what the planners need to act on it."""

    code: str
    label: str
    notes: str
    weight: float
    region: str
    owner_id: str
    model_id: str
    status: WeightedSchemaDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedSchemaDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedSchemaDraftStatus) -> bool:
        match self.status:
            case WeightedSchemaDraftStatus.OPEN:
                return next_ == WeightedSchemaDraftStatus.REOPENED
            case WeightedSchemaDraftStatus.IN_REVIEW:
                match next_:
                    case WeightedSchemaDraftStatus.REOPENED:
                        return True
                return False
            case WeightedSchemaDraftStatus.RESOLVED:
                return next_ == WeightedSchemaDraftStatus.REOPENED
            case WeightedSchemaDraftStatus.REOPENED:
                match next_:
                    case WeightedSchemaDraftStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedSchemaDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schema draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted schema draft'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> WeightedSchemaDraft:
        return WeightedSchemaDraft(
            code=self.code,
            label=self.label,
            notes=self.notes,
            weight=self.weight,
            region=self.region,
            owner_id=self.owner_id,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_schema_draft(code: str, label: str) -> WeightedSchemaDraft:
    """Starts a weighted schema draft in status open."""
    return WeightedSchemaDraft(
        code=code,
        label=label,
        notes="",
        weight=0.0,
        region="",
        owner_id="",
        model_id="",
        status=WeightedSchemaDraftStatus.OPEN,
    )


class WeightedSchemaDraftRule(Protocol):
    """A rule a weighted schema draft must pass. Check returns its problems, or none."""

    def check(self, item: WeightedSchemaDraft) -> list[str]: ...


@dataclass
class WeightedSchemaDraftWeightRangeRule:
    min: float
    max: float

    def check(self, item: WeightedSchemaDraft) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedSchemaDraftLabelLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaDraftRegionLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaDraft) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaDraftCodeLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaDraftRequiredLabelRule:
    message: str

    def check(self, item: WeightedSchemaDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedSchemaDraftNotesLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaDraft) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaDraftValidator:
    """Runs every rule of a weighted schema draft."""

    rules: list[WeightedSchemaDraftRule]

    def validate(self, item: WeightedSchemaDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedSchemaDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedSchemaDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_schema_draft_validator() -> WeightedSchemaDraftValidator:
    return WeightedSchemaDraftValidator(
        rules=[WeightedSchemaDraftWeightRangeRule(min=2.7, max=4428.4), WeightedSchemaDraftLabelLengthRule(max_length=16), WeightedSchemaDraftRegionLengthRule(max_length=120), WeightedSchemaDraftCodeLengthRule(max_length=255), WeightedSchemaDraftRequiredLabelRule(message="weighted schema draft needs this field"), WeightedSchemaDraftNotesLengthRule(max_length=80)],
    )


class WeightedSchemaDraftAdjuster(Protocol):
    """One step of the weighted schema draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedSchemaDraft, value: float) -> float: ...


@dataclass
class RegionWeightedSchemaDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WeightedSchemaDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedSchemaDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedSchemaDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedSchemaDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedSchemaDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedSchemaDraftEngine:
    """Runs the weighted schema draft steps in order and keeps a trace of each."""

    steps: list[WeightedSchemaDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedSchemaDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedSchemaDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_schema_draft_engine() -> WeightedSchemaDraftEngine:
    return WeightedSchemaDraftEngine(
        steps=[RegionWeightedSchemaDraftAdjuster(factors={"online": 1.25, "south": 1.36, "east": 0.83}), RoundingWeightedSchemaDraftAdjuster(step=0.25), PercentWeightedSchemaDraftAdjuster(percent=-5.6)],
        trace=[],
        floor=1.0,
        ceiling=93568.6,
    )


@dataclass
class WeightedSchemaDraftReport:
    """Totals of weighted schema drafts by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_weighted_schema_draft_report(
    title: str,
    items: list[WeightedSchemaDraft],
    clock: Clock,
) -> WeightedSchemaDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedSchemaDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_schema_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_schema_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_schema_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def weighted_schema_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
