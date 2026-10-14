"""Metric audits: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricAuditStatus(StrEnum):
    """Where a metric audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MetricAudit:
    """The record of a metric audit and its current status."""

    code: str
    name: str
    checksum: str
    ratio: float
    minimum: float
    partition: str
    sequence: int
    status: MetricAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MetricAuditStatus) -> bool:
        match self.status:
            case MetricAuditStatus.DRAFT:
                return next_ == MetricAuditStatus.ACTIVE
            case MetricAuditStatus.PENDING:
                return next_ == MetricAuditStatus.ACTIVE or next_ == MetricAuditStatus.CLOSED
            case MetricAuditStatus.ACTIVE:
                return next_ == MetricAuditStatus.CLOSED
            case MetricAuditStatus.SUSPENDED:
                match next_:
                    case MetricAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(self.minimum * float(self.sequence), 2)

    def copy(self) -> MetricAudit:
        return MetricAudit(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            ratio=self.ratio,
            minimum=self.minimum,
            partition=self.partition,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_metric_audit(code: str, name: str) -> MetricAudit:
    """Starts a metric audit in status draft."""
    return MetricAudit(
        code=code,
        name=name,
        checksum="",
        ratio=0.0,
        minimum=0.0,
        partition="",
        sequence=0,
        status=MetricAuditStatus.DRAFT,
    )


class MetricAuditRule(Protocol):
    """A rule a metric audit must pass. Check returns its problems, or none."""

    def check(self, item: MetricAudit) -> list[str]: ...


@dataclass
class MetricAuditSequenceRangeRule:
    min: int
    max: int

    def check(self, item: MetricAudit) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricAuditMinimumRangeRule:
    min: float
    max: float

    def check(self, item: MetricAudit) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class MetricAuditPartitionLengthRule:
    max_length: int

    def check(self, item: MetricAudit) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricAuditRequiredNameRule:
    message: str

    def check(self, item: MetricAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricAuditCodeLengthRule:
    max_length: int

    def check(self, item: MetricAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricAuditRequiredCodeRule:
    message: str

    def check(self, item: MetricAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricAuditValidator:
    """Runs every rule of a metric audit."""

    rules: list[MetricAuditRule]

    def validate(self, item: MetricAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_audit_validator() -> MetricAuditValidator:
    return MetricAuditValidator(
        rules=[MetricAuditSequenceRangeRule(min=32, max=255), MetricAuditMinimumRangeRule(min=8.8, max=376.4), MetricAuditPartitionLengthRule(max_length=1000), MetricAuditRequiredNameRule(message="metric audit needs this field"), MetricAuditCodeLengthRule(max_length=120), MetricAuditRequiredCodeRule(message="metric audit needs this field")],
    )


class MetricAuditFactor(Protocol):
    """One step of the metric audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricAudit, value: float) -> float: ...


@dataclass
class RoundingMetricAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentMetricAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricAuditRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: MetricAudit, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class CapMetricAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumMetricAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MetricAuditEngine:
    """Runs the metric audit steps in order and keeps a trace of each."""

    steps: list[MetricAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricAudit) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_audit_engine() -> MetricAuditEngine:
    return MetricAuditEngine(
        steps=[RoundingMetricAuditAdjuster(step=0.05), PercentMetricAuditAdjuster(percent=19.6), MetricAuditRatioOffsetAdjuster(weight=0.43), CapMetricAuditAdjuster(cap=16603.0), MinimumMetricAuditAdjuster(minimum=33.9)],
        trace=[],
        floor=1.2,
        ceiling=72824.6,
    )


@dataclass
class MetricAuditView:
    """How screens and exports show a metric audit."""

    code_text: str
    name: str
    checksum: str
    ratio: str
    minimum_text: str
    partition: str
    sequence: str
    status_label: str


def to_metric_audit_view(item: MetricAudit) -> MetricAuditView:
    return MetricAuditView(
        code_text=truncate(item.code, 64),
        name=truncate(item.name, 40),
        checksum=item.checksum,
        ratio=format(item.ratio, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        partition=item.partition,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_metric_audit_views(items: list[MetricAudit]) -> list[MetricAuditView]:
    views: list[MetricAuditView] = []
    for item in items:
        views.append(to_metric_audit_view(item))
    return views


def sum_metric_audit_view(view: MetricAuditView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_minimum = float(view.minimum_text)
    parsed_sequence = int(view.sequence)
    return parsed_ratio + parsed_minimum + float(parsed_sequence)


@dataclass
class MetricAuditReport:
    """Totals of metric audits by name."""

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


def build_metric_audit_report(title: str, items: list[MetricAudit], clock: Clock) -> MetricAuditReport:
    groups: dict[str, list[MetricAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MetricAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return MetricAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_metric_audit_code(code: str) -> str:
    """Puts a metric audit code in its canonical MA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MA-"):
        return clean
    return f"MA-{clean.replace(' ', '-')}"


def metric_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def metric_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36070.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36070.0:
            break
        spent += amount
        accepted += 1
    return accepted
