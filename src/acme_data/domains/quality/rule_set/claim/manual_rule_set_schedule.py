"""Manual rule set schedules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualRuleSetScheduleStatus(StrEnum):
    """Where a manual rule set schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualRuleSetSchedule:
    """A manual rule set schedule as the rule set team keeps it."""

    code: str
    name: str
    score: float
    cost: float
    label: str
    status: ManualRuleSetScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRuleSetScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualRuleSetScheduleStatus) -> bool:
        match self.status:
            case ManualRuleSetScheduleStatus.REQUESTED:
                return next_ == ManualRuleSetScheduleStatus.GRANTED or next_ == ManualRuleSetScheduleStatus.REVOKED
            case ManualRuleSetScheduleStatus.GRANTED:
                return next_ == ManualRuleSetScheduleStatus.REVOKED or next_ == ManualRuleSetScheduleStatus.EXPIRED
            case ManualRuleSetScheduleStatus.REVOKED:
                return next_ == ManualRuleSetScheduleStatus.EXPIRED
        return False

    def move_to(self, next_: ManualRuleSetScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rule set schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual rule set schedule'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.cost - self.score, 2)

    def copy(self) -> ManualRuleSetSchedule:
        return ManualRuleSetSchedule(
            code=self.code,
            name=self.name,
            score=self.score,
            cost=self.cost,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_rule_set_schedule(code: str, name: str) -> ManualRuleSetSchedule:
    """Starts a manual rule set schedule in status requested."""
    return ManualRuleSetSchedule(
        code=code,
        name=name,
        score=0.0,
        cost=0.0,
        label="",
        status=ManualRuleSetScheduleStatus.REQUESTED,
    )


class ManualRuleSetScheduleRule(Protocol):
    """A rule a manual rule set schedule must pass. Check returns its problems, or none."""

    def check(self, item: ManualRuleSetSchedule) -> list[str]: ...


@dataclass
class ManualRuleSetScheduleRequiredCodeRule:
    message: str

    def check(self, item: ManualRuleSetSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRuleSetScheduleNameLengthRule:
    max_length: int

    def check(self, item: ManualRuleSetSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRuleSetScheduleLabelLengthRule:
    max_length: int

    def check(self, item: ManualRuleSetSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRuleSetScheduleValidator:
    """Runs every rule of a manual rule set schedule."""

    rules: list[ManualRuleSetScheduleRule]

    def validate(self, item: ManualRuleSetSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRuleSetSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRuleSetSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rule_set_schedule_validator() -> ManualRuleSetScheduleValidator:
    return ManualRuleSetScheduleValidator(
        rules=[ManualRuleSetScheduleRequiredCodeRule(message="manual rule set schedule needs this field"), ManualRuleSetScheduleNameLengthRule(max_length=16), ManualRuleSetScheduleLabelLengthRule(max_length=86400)],
    )


class ManualRuleSetScheduleStep(Protocol):
    """One step of the manual rule set schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRuleSetSchedule, value: float) -> float: ...


@dataclass
class TieredManualRuleSetScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRuleSetSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualRuleSetScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRuleSetSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualRuleSetScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualRuleSetSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualRuleSetScheduleEngine:
    """Runs the manual rule set schedule steps in order and keeps a trace of each."""

    steps: list[ManualRuleSetScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualRuleSetSchedule) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRuleSetSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_rule_set_schedule_engine(flags: Registry) -> ManualRuleSetScheduleEngine:
    return ManualRuleSetScheduleEngine(
        steps=[TieredManualRuleSetScheduleAdjuster(bounds=[302.0, 5506.0, 5515.0], rates=[0.83, 0.8, 0.89]), FlaggedManualRuleSetScheduleAdjuster(flags=flags, flag="manual-rule-set-schedule-global", percent=3.0), MinimumManualRuleSetScheduleAdjuster(minimum=17.2)],
        trace=[],
        floor=1.1,
        ceiling=75405.7,
    )


@dataclass
class ManualRuleSetScheduleView:
    """How screens and exports show a manual rule set schedule."""

    code: str
    name_text: str
    score: str
    cost: str
    label_text: str
    status_label: str


def to_manual_rule_set_schedule_view(item: ManualRuleSetSchedule) -> ManualRuleSetScheduleView:
    return ManualRuleSetScheduleView(
        code=item.code,
        name_text=item.name,
        score=format(item.score, ".2f"),
        cost=format(item.cost, ".2f"),
        label_text=truncate(item.label, 64),
        status_label=f"{item.status}".upper(),
    )


def to_manual_rule_set_schedule_views(items: list[ManualRuleSetSchedule]) -> list[ManualRuleSetScheduleView]:
    views: list[ManualRuleSetScheduleView] = []
    for item in items:
        views.append(to_manual_rule_set_schedule_view(item))
    return views


def sum_manual_rule_set_schedule_view(view: ManualRuleSetScheduleView) -> float:
    parsed_score = float(view.score)
    parsed_cost = float(view.cost)
    return parsed_score + parsed_cost


@dataclass
class ManualRuleSetScheduleReport:
    """Totals of manual rule set schedules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_manual_rule_set_schedule_report(
    title: str,
    items: list[ManualRuleSetSchedule],
    clock: Clock,
) -> ManualRuleSetScheduleReport:
    groups: dict[str, list[ManualRuleSetSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualRuleSetSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ManualRuleSetScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_manual_rule_set_schedule(score: float) -> str:
    """Names the band a manual rule set schedule score falls in."""
    if score < 28.9:
        return "medium"
    if score < 41.3:
        return "minimal"
    if score < 46.3:
        return "low"
    if score < 70.0:
        return "high"
    return "watch"


def manual_rule_set_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_manual_rule_set_schedule_code(code: str) -> str:
    """Puts a manual rule set schedule code in its canonical MRSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRSS-"):
        return clean
    return f"MRSS-{clean.replace(' ', '-')}"


def merge_manual_rule_set_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
