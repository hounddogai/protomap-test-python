"""Default export records: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultExportRecordStatus(StrEnum):
    """Where a default export record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultExportRecord:
    """One default export record, with what the planners need to act on it."""

    code: str
    title: str
    margin: float
    drift: float
    pinned: bool
    column: str
    freshness_hours: int
    priority: int
    label: str
    status: DefaultExportRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExportRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultExportRecordStatus) -> bool:
        match self.status:
            case DefaultExportRecordStatus.OPEN:
                return next_ == DefaultExportRecordStatus.IN_REVIEW or next_ == DefaultExportRecordStatus.ARCHIVED
            case DefaultExportRecordStatus.IN_REVIEW:
                match next_:
                    case DefaultExportRecordStatus.RESOLVED | DefaultExportRecordStatus.REOPENED:
                        return True
                return False
            case DefaultExportRecordStatus.RESOLVED:
                return next_ == DefaultExportRecordStatus.REOPENED or next_ == DefaultExportRecordStatus.ARCHIVED
            case DefaultExportRecordStatus.REOPENED:
                return next_ == DefaultExportRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultExportRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default export record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.priority), 2)

    def copy(self) -> DefaultExportRecord:
        return DefaultExportRecord(
            code=self.code,
            title=self.title,
            margin=self.margin,
            drift=self.drift,
            pinned=self.pinned,
            column=self.column,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_export_record(code: str, title: str) -> DefaultExportRecord:
    """Starts a default export record in status open."""
    return DefaultExportRecord(
        code=code,
        title=title,
        margin=0.0,
        drift=0.0,
        pinned=False,
        column="",
        freshness_hours=0,
        priority=0,
        label="",
        status=DefaultExportRecordStatus.OPEN,
    )


class DefaultExportRecordRule(Protocol):
    """A rule a default export record must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExportRecord) -> list[str]: ...


@dataclass
class DefaultExportRecordMarginRangeRule:
    min: float
    max: float

    def check(self, item: DefaultExportRecord) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExportRecordPriorityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultExportRecord) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class DefaultExportRecordRequiredCodeRule:
    message: str

    def check(self, item: DefaultExportRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportRecordTitleLengthRule:
    max_length: int

    def check(self, item: DefaultExportRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportRecordLabelLengthRule:
    max_length: int

    def check(self, item: DefaultExportRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportRecordFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DefaultExportRecord) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExportRecordValidator:
    """Runs every rule of a default export record."""

    rules: list[DefaultExportRecordRule]

    def validate(self, item: DefaultExportRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExportRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExportRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_export_record_validator() -> DefaultExportRecordValidator:
    return DefaultExportRecordValidator(
        rules=[DefaultExportRecordMarginRangeRule(min=5.5, max=958.0), DefaultExportRecordPriorityRangeRule(min=80, max=120), DefaultExportRecordRequiredCodeRule(message="default export record needs this field"), DefaultExportRecordTitleLengthRule(max_length=16), DefaultExportRecordLabelLengthRule(max_length=86400), DefaultExportRecordFreshnessHoursRangeRule(min=1000, max=86400)],
    )


class DefaultExportRecordAdjuster(Protocol):
    """One step of the default export record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExportRecord, value: float) -> float: ...


@dataclass
class TitleDefaultExportRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultExportRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDefaultExportRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultExportRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultExportRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultExportRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultExportRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultExportRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultExportRecordEngine:
    """Runs the default export record steps in order and keeps a trace of each."""

    steps: list[DefaultExportRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultExportRecord) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[DefaultExportRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_export_record_engine() -> DefaultExportRecordEngine:
    return DefaultExportRecordEngine(
        steps=[TitleDefaultExportRecordAdjuster(factors={"central": 1.09}), MinimumDefaultExportRecordAdjuster(minimum=41.4), PercentDefaultExportRecordAdjuster(percent=-12.7), RoundingDefaultExportRecordAdjuster(step=0.05)],
        trace=[],
        floor=1.5,
        ceiling=59642.9,
    )


@dataclass
class DefaultExportRecordView:
    """How screens and exports show a default export record."""

    code: str
    title: str
    margin: str
    drift: str
    pinned: str
    column_text: str
    freshness_hours_text: str
    priority: str
    label: str
    status_label: str


def to_default_export_record_view(item: DefaultExportRecord) -> DefaultExportRecordView:
    return DefaultExportRecordView(
        code=item.code,
        title=truncate(item.title, 40),
        margin=format(item.margin, ".2f"),
        drift=format(item.drift, ".2f"),
        pinned=f"{item.pinned}",
        column_text=truncate(item.column, 80),
        freshness_hours_text=str(item.freshness_hours),
        priority=str(item.priority),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_default_export_record_views(items: list[DefaultExportRecord]) -> list[DefaultExportRecordView]:
    views: list[DefaultExportRecordView] = []
    for item in items:
        views.append(to_default_export_record_view(item))
    return views


def sum_default_export_record_view(view: DefaultExportRecordView) -> float:
    parsed_margin = float(view.margin)
    parsed_drift = float(view.drift)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_margin + parsed_drift + float(parsed_freshness_hours)


@dataclass
class DefaultExportRecordReport:
    """Totals of default export records by title."""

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


def build_default_export_record_report(
    title: str,
    items: list[DefaultExportRecord],
    clock: Clock,
) -> DefaultExportRecordReport:
    groups: dict[str, list[DefaultExportRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultExportRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return DefaultExportRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_export_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def default_export_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29680.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29680.0:
            break
        spent += amount
        accepted += 1
    return accepted
