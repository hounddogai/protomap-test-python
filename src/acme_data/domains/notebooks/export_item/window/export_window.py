"""Export windows: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportWindowStatus(StrEnum):
    """Where a export window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExportWindow:
    """A export window as the export team keeps it."""

    code: str
    label: str
    job_id: str
    cost: float
    attempts: int
    version: int
    accuracy: float
    capacity: int
    active: bool
    status: ExportWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExportWindowStatus) -> bool:
        match self.status:
            case ExportWindowStatus.CREATED:
                match next_:
                    case ExportWindowStatus.VALIDATED | ExportWindowStatus.PUBLISHED:
                        return True
                return False
            case ExportWindowStatus.VALIDATED:
                return next_ == ExportWindowStatus.RETIRED
            case ExportWindowStatus.PUBLISHED:
                match next_:
                    case ExportWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(float(self.version) - self.accuracy, 2)

    def copy(self) -> ExportWindow:
        return ExportWindow(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            cost=self.cost,
            attempts=self.attempts,
            version=self.version,
            accuracy=self.accuracy,
            capacity=self.capacity,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_export_window(code: str, label: str) -> ExportWindow:
    """Starts a export window in status created."""
    return ExportWindow(
        code=code,
        label=label,
        job_id="",
        cost=0.0,
        attempts=0,
        version=0,
        accuracy=0.0,
        capacity=0,
        active=False,
        status=ExportWindowStatus.CREATED,
    )


class ExportWindowRule(Protocol):
    """A rule a export window must pass. Check returns its problems, or none."""

    def check(self, item: ExportWindow) -> list[str]: ...


@dataclass
class ExportWindowCodePrefixRule:
    prefix: str

    def check(self, item: ExportWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportWindowVersionRangeRule:
    min: int
    max: int

    def check(self, item: ExportWindow) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ExportWindowLabelLengthRule:
    max_length: int

    def check(self, item: ExportWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportWindowAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ExportWindow) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportWindowJobIdLengthRule:
    max_length: int

    def check(self, item: ExportWindow) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportWindowValidator:
    """Runs every rule of a export window."""

    rules: list[ExportWindowRule]

    def validate(self, item: ExportWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_window_validator() -> ExportWindowValidator:
    return ExportWindowValidator(
        rules=[ExportWindowCodePrefixRule(prefix="X"), ExportWindowVersionRangeRule(min=255, max=255), ExportWindowLabelLengthRule(max_length=120), ExportWindowAccuracyRangeRule(min=5.2, max=3251.9), ExportWindowJobIdLengthRule(max_length=255)],
    )


@dataclass
class ExportWindowReport:
    """Totals of export windows by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_export_window_report(title: str, items: list[ExportWindow], clock: Clock) -> ExportWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ExportWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def export_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_export_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
