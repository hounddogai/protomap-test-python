"""Legacy evaluation records: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyEvaluationRecordStatus(StrEnum):
    """Where a legacy evaluation record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyEvaluationRecord:
    """A legacy evaluation record. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    revision: int
    owner_team: str
    pinned: bool
    feature_name: str
    locale: str
    status: LegacyEvaluationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyEvaluationRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyEvaluationRecordStatus) -> bool:
        match self.status:
            case LegacyEvaluationRecordStatus.OPEN:
                match next_:
                    case LegacyEvaluationRecordStatus.ARCHIVED:
                        return True
                return False
            case LegacyEvaluationRecordStatus.IN_REVIEW:
                return next_ == LegacyEvaluationRecordStatus.ARCHIVED
            case LegacyEvaluationRecordStatus.RESOLVED:
                match next_:
                    case LegacyEvaluationRecordStatus.ARCHIVED:
                        return True
                return False
            case LegacyEvaluationRecordStatus.REOPENED:
                return next_ == LegacyEvaluationRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyEvaluationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy evaluation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(float(self.updated_at) + float(self.revision), 2)

    def copy(self) -> LegacyEvaluationRecord:
        return LegacyEvaluationRecord(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            revision=self.revision,
            owner_team=self.owner_team,
            pinned=self.pinned,
            feature_name=self.feature_name,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_evaluation_record(code: str, name: str) -> LegacyEvaluationRecord:
    """Starts a legacy evaluation record in status open."""
    return LegacyEvaluationRecord(
        code=code,
        name=name,
        updated_at=0,
        revision=0,
        owner_team="",
        pinned=False,
        feature_name="",
        locale="",
        status=LegacyEvaluationRecordStatus.OPEN,
    )


class LegacyEvaluationRecordRule(Protocol):
    """A rule a legacy evaluation record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyEvaluationRecord) -> list[str]: ...


@dataclass
class LegacyEvaluationRecordRequiredOwnerTeamRule:
    message: str

    def check(self, item: LegacyEvaluationRecord) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyEvaluationRecordUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyEvaluationRecord) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class LegacyEvaluationRecordOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LegacyEvaluationRecord) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyEvaluationRecordValidator:
    """Runs every rule of a legacy evaluation record."""

    rules: list[LegacyEvaluationRecordRule]

    def validate(self, item: LegacyEvaluationRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyEvaluationRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyEvaluationRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_evaluation_record_validator() -> LegacyEvaluationRecordValidator:
    return LegacyEvaluationRecordValidator(
        rules=[LegacyEvaluationRecordRequiredOwnerTeamRule(message="legacy evaluation record needs an entry"), LegacyEvaluationRecordUpdatedAtRangeRule(min=120, max=1000), LegacyEvaluationRecordOwnerTeamLengthRule(max_length=64)],
    )


class LegacyEvaluationRecordFactor(Protocol):
    """One step of the legacy evaluation record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyEvaluationRecord, value: float) -> float: ...


@dataclass
class LegacyEvaluationRecordUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: LegacyEvaluationRecord, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class PercentLegacyEvaluationRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyEvaluationRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyEvaluationRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyEvaluationRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyEvaluationRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyEvaluationRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamLegacyEvaluationRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LegacyEvaluationRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyEvaluationRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyEvaluationRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyEvaluationRecordEngine:
    """Runs the legacy evaluation record steps in order and keeps a trace of each."""

    steps: list[LegacyEvaluationRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyEvaluationRecord) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyEvaluationRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_evaluation_record_engine() -> LegacyEvaluationRecordEngine:
    return LegacyEvaluationRecordEngine(
        steps=[LegacyEvaluationRecordUpdatedAtOffsetAdjuster(weight=0.82), PercentLegacyEvaluationRecordAdjuster(percent=-8.5), CapLegacyEvaluationRecordAdjuster(cap=4073.0), TieredLegacyEvaluationRecordAdjuster(bounds=[1329.0, 2980.0, 8765.0], rates=[1.19, 1.02, 0.81]), OwnerTeamLegacyEvaluationRecordAdjuster(factors={"south": 1.2, "east": 1.13}), MinimumLegacyEvaluationRecordAdjuster(minimum=2.0)],
        trace=[],
        floor=4.8,
        ceiling=93504.7,
    )


@dataclass
class LegacyEvaluationRecordView:
    """How screens and exports show a legacy evaluation record."""

    code: str
    name: str
    updated_at_text: str
    revision: str
    owner_team_text: str
    pinned_text: str
    feature_name: str
    locale_text: str
    status_label: str


def to_legacy_evaluation_record_view(item: LegacyEvaluationRecord) -> LegacyEvaluationRecordView:
    return LegacyEvaluationRecordView(
        code=item.code,
        name=item.name,
        updated_at_text=str(item.updated_at),
        revision=str(item.revision),
        owner_team_text=item.owner_team,
        pinned_text=f"{item.pinned}",
        feature_name=item.feature_name,
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_evaluation_record_views(items: list[LegacyEvaluationRecord]) -> list[LegacyEvaluationRecordView]:
    views: list[LegacyEvaluationRecordView] = []
    for item in items:
        views.append(to_legacy_evaluation_record_view(item))
    return views


def sum_legacy_evaluation_record_view(view: LegacyEvaluationRecordView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_revision = int(view.revision)
    return float(parsed_updated_at) + float(parsed_revision)


@dataclass
class LegacyEvaluationRecordReport:
    """Totals of legacy evaluation records by owner team."""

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


def build_legacy_evaluation_record_report(
    title: str,
    items: list[LegacyEvaluationRecord],
    clock: Clock,
) -> LegacyEvaluationRecordReport:
    groups: dict[str, list[LegacyEvaluationRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyEvaluationRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return LegacyEvaluationRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_legacy_evaluation_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_evaluation_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def legacy_evaluation_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55062.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55062.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_evaluation_record(score: float) -> str:
    """Names the band a legacy evaluation record score falls in."""
    if score < 39.5:
        return "elevated"
    if score < 43.1:
        return "low"
    if score < 58.8:
        return "medium"
    return "ok"
