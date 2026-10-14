"""Audit windows: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditWindowStatus(StrEnum):
    """Where a audit window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditWindow:
    """A audit window. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    bytes_scanned: int
    starts_at: int
    cost: float
    sequence: int
    segment: str
    rate: float
    status: AuditWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditWindowStatus) -> bool:
        match self.status:
            case AuditWindowStatus.DRAFT:
                return next_ == AuditWindowStatus.CLOSED
            case AuditWindowStatus.PENDING:
                return next_ == AuditWindowStatus.ACTIVE
            case AuditWindowStatus.ACTIVE:
                match next_:
                    case AuditWindowStatus.SUSPENDED | AuditWindowStatus.CLOSED:
                        return True
                return False
            case AuditWindowStatus.SUSPENDED:
                return next_ == AuditWindowStatus.CLOSED
        return False

    def move_to(self, next_: AuditWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(self.rate - float(self.sequence), 2)

    def copy(self) -> AuditWindow:
        return AuditWindow(
            code=self.code,
            label=self.label,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            starts_at=self.starts_at,
            cost=self.cost,
            sequence=self.sequence,
            segment=self.segment,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_audit_window(code: str, label: str) -> AuditWindow:
    """Starts a audit window in status draft."""
    return AuditWindow(
        code=code,
        label=label,
        score=0.0,
        bytes_scanned=0,
        starts_at=0,
        cost=0.0,
        sequence=0,
        segment="",
        rate=0.0,
        status=AuditWindowStatus.DRAFT,
    )


class AuditWindowRule(Protocol):
    """A rule a audit window must pass. Check returns its problems, or none."""

    def check(self, item: AuditWindow) -> list[str]: ...


@dataclass
class AuditWindowRequiredLabelRule:
    message: str

    def check(self, item: AuditWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditWindowCostRangeRule:
    min: float
    max: float

    def check(self, item: AuditWindow) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class AuditWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AuditWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class AuditWindowStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: AuditWindow) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditWindowCodePrefixRule:
    prefix: str

    def check(self, item: AuditWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditWindowLabelLengthRule:
    max_length: int

    def check(self, item: AuditWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditWindowValidator:
    """Runs every rule of a audit window."""

    rules: list[AuditWindowRule]

    def validate(self, item: AuditWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_window_validator() -> AuditWindowValidator:
    return AuditWindowValidator(
        rules=[AuditWindowRequiredLabelRule(message="audit window needs an entry"), AuditWindowCostRangeRule(min=9.6, max=2224.4), AuditWindowAllowedCodeRule(allowed=["capped", "capped"]), AuditWindowStartsAtRangeRule(min=1000, max=3600), AuditWindowCodePrefixRule(prefix="REF"), AuditWindowLabelLengthRule(max_length=3600)],
    )


class AuditWindowModifier(Protocol):
    """One step of the audit window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditWindow, value: float) -> float: ...


@dataclass
class SegmentAuditWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AuditWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAuditWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAuditWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditWindowEngine:
    """Runs the audit window steps in order and keeps a trace of each."""

    steps: list[AuditWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditWindow) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[AuditWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_window_engine(flags: Registry) -> AuditWindowEngine:
    return AuditWindowEngine(
        steps=[SegmentAuditWindowAdjuster(factors={"south": 0.72}), TieredAuditWindowAdjuster(bounds=[7080.0, 9149.0], rates=[0.97, 0.95]), FlaggedAuditWindowAdjuster(flags=flags, flag="audit-window-legacy", percent=2.5)],
        trace=[],
        floor=3.2,
        ceiling=39372.8,
    )


@dataclass
class AuditWindowReport:
    """Totals of audit windows by segment."""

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


def build_audit_window_report(title: str, items: list[AuditWindow], clock: Clock) -> AuditWindowReport:
    groups: dict[str, list[AuditWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return AuditWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def audit_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60871.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60871.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_audit_window_code(code: str) -> str:
    """Puts a audit window code in its canonical AW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AW-"):
        return clean
    return f"AW-{clean.replace(' ', '-')}"
