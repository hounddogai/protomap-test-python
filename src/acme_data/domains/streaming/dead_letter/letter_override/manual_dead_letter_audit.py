"""Manual dead letter audits: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualDeadLetterAuditStatus(StrEnum):
    """Where a manual dead letter audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualDeadLetterAudit:
    """The record of a manual dead letter audit and its current status."""

    code: str
    name: str
    pinned: bool
    ends_at: int
    starts_at: int
    country: str
    status: ManualDeadLetterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeadLetterAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualDeadLetterAuditStatus) -> bool:
        match self.status:
            case ManualDeadLetterAuditStatus.PLANNED:
                return next_ == ManualDeadLetterAuditStatus.COMPLETED
            case ManualDeadLetterAuditStatus.SCHEDULED:
                match next_:
                    case ManualDeadLetterAuditStatus.CANCELLED:
                        return True
                return False
            case ManualDeadLetterAuditStatus.IN_PROGRESS:
                match next_:
                    case ManualDeadLetterAuditStatus.CANCELLED:
                        return True
                return False
            case ManualDeadLetterAuditStatus.COMPLETED:
                match next_:
                    case ManualDeadLetterAuditStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDeadLetterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dead letter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(float(self.ends_at) - float(self.starts_at), 2)

    def copy(self) -> ManualDeadLetterAudit:
        return ManualDeadLetterAudit(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            ends_at=self.ends_at,
            starts_at=self.starts_at,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_dead_letter_audit(code: str, name: str) -> ManualDeadLetterAudit:
    """Starts a manual dead letter audit in status planned."""
    return ManualDeadLetterAudit(
        code=code,
        name=name,
        pinned=False,
        ends_at=0,
        starts_at=0,
        country="",
        status=ManualDeadLetterAuditStatus.PLANNED,
    )


class ManualDeadLetterAuditRule(Protocol):
    """A rule a manual dead letter audit must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeadLetterAudit) -> list[str]: ...


@dataclass
class ManualDeadLetterAuditStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualDeadLetterAudit) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ManualDeadLetterAuditCountryLengthRule:
    max_length: int

    def check(self, item: ManualDeadLetterAudit) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeadLetterAuditNameLengthRule:
    max_length: int

    def check(self, item: ManualDeadLetterAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeadLetterAuditValidator:
    """Runs every rule of a manual dead letter audit."""

    rules: list[ManualDeadLetterAuditRule]

    def validate(self, item: ManualDeadLetterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDeadLetterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeadLetterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dead_letter_audit_validator() -> ManualDeadLetterAuditValidator:
    return ManualDeadLetterAuditValidator(
        rules=[ManualDeadLetterAuditStartsAtRangeRule(min=16, max=3600), ManualDeadLetterAuditCountryLengthRule(max_length=86400), ManualDeadLetterAuditNameLengthRule(max_length=120)],
    )


class ManualDeadLetterAuditStep(Protocol):
    """One step of the manual dead letter audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeadLetterAudit, value: float) -> float: ...


@dataclass
class FlaggedManualDeadLetterAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualDeadLetterAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualDeadLetterAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDeadLetterAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingManualDeadLetterAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDeadLetterAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualDeadLetterAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualDeadLetterAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualDeadLetterAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualDeadLetterAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualDeadLetterAuditEngine:
    """Runs the manual dead letter audit steps in order and keeps a trace of each."""

    steps: list[ManualDeadLetterAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualDeadLetterAudit) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ManualDeadLetterAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_dead_letter_audit_engine(flags: Registry) -> ManualDeadLetterAuditEngine:
    return ManualDeadLetterAuditEngine(
        steps=[FlaggedManualDeadLetterAuditAdjuster(flags=flags, flag="manual-dead-letter-audit-batched", percent=9.7), CapManualDeadLetterAuditAdjuster(cap=15273.0), RoundingManualDeadLetterAuditAdjuster(step=0.05), PercentManualDeadLetterAuditAdjuster(percent=21.4), MinimumManualDeadLetterAuditAdjuster(minimum=43.6)],
        trace=[],
        floor=2.1,
        ceiling=32327.8,
    )


@dataclass
class ManualDeadLetterAuditView:
    """How screens and exports show a manual dead letter audit."""

    code_text: str
    name: str
    pinned: str
    ends_at: str
    starts_at: str
    country: str
    status_label: str


def to_manual_dead_letter_audit_view(item: ManualDeadLetterAudit) -> ManualDeadLetterAuditView:
    return ManualDeadLetterAuditView(
        code_text=item.code,
        name=item.name,
        pinned=f"{item.pinned}",
        ends_at=str(item.ends_at),
        starts_at=str(item.starts_at),
        country=truncate(item.country, 120),
        status_label=f"{item.status}".upper(),
    )


def to_manual_dead_letter_audit_views(items: list[ManualDeadLetterAudit]) -> list[ManualDeadLetterAuditView]:
    views: list[ManualDeadLetterAuditView] = []
    for item in items:
        views.append(to_manual_dead_letter_audit_view(item))
    return views


def sum_manual_dead_letter_audit_view(view: ManualDeadLetterAuditView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_ends_at) + float(parsed_starts_at)


@dataclass
class ManualDeadLetterAuditReport:
    """Totals of manual dead letter audits by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_manual_dead_letter_audit_report(
    title: str,
    items: list[ManualDeadLetterAudit],
    clock: Clock,
) -> ManualDeadLetterAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualDeadLetterAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_dead_letter_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def manual_dead_letter_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
