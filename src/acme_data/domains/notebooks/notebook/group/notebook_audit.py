"""Notebook audits: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookAuditStatus(StrEnum):
    """Where a notebook audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookAudit:
    """The record of a notebook audit and its current status."""

    code: str
    title: str
    region: str
    source: str
    sequence: int
    feature_name: str
    label: str
    grace_days: int
    dataset_id: str
    status: NotebookAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookAuditStatus) -> bool:
        match self.status:
            case NotebookAuditStatus.PROPOSED:
                match next_:
                    case NotebookAuditStatus.APPROVED:
                        return True
                return False
            case NotebookAuditStatus.APPROVED:
                match next_:
                    case NotebookAuditStatus.WITHDRAWN:
                        return True
                return False
            case NotebookAuditStatus.REJECTED:
                match next_:
                    case NotebookAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) - float(self.grace_days), 2)

    def copy(self) -> NotebookAudit:
        return NotebookAudit(
            code=self.code,
            title=self.title,
            region=self.region,
            source=self.source,
            sequence=self.sequence,
            feature_name=self.feature_name,
            label=self.label,
            grace_days=self.grace_days,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_notebook_audit(code: str, title: str) -> NotebookAudit:
    """Starts a notebook audit in status proposed."""
    return NotebookAudit(
        code=code,
        title=title,
        region="",
        source="",
        sequence=0,
        feature_name="",
        label="",
        grace_days=0,
        dataset_id="",
        status=NotebookAuditStatus.PROPOSED,
    )


class NotebookAuditRule(Protocol):
    """A rule a notebook audit must pass. Check returns its problems, or none."""

    def check(self, item: NotebookAudit) -> list[str]: ...


@dataclass
class NotebookAuditRegionLengthRule:
    max_length: int

    def check(self, item: NotebookAudit) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookAuditRequiredSourceRule:
    message: str

    def check(self, item: NotebookAudit) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookAuditAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: NotebookAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is not allowed"]
        return []


@dataclass
class NotebookAuditValidator:
    """Runs every rule of a notebook audit."""

    rules: list[NotebookAuditRule]

    def validate(self, item: NotebookAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_audit_validator() -> NotebookAuditValidator:
    return NotebookAuditValidator(
        rules=[NotebookAuditRegionLengthRule(max_length=3600), NotebookAuditRequiredSourceRule(message="notebook audit needs a value"), NotebookAuditAllowedDatasetIdRule(allowed=["legacy"])],
    )


class NotebookAuditAdjuster(Protocol):
    """One step of the notebook audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookAudit, value: float) -> float: ...


@dataclass
class RoundingNotebookAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapNotebookAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionNotebookAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: NotebookAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentNotebookAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NotebookAuditGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: NotebookAudit, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TieredNotebookAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookAuditEngine:
    """Runs the notebook audit steps in order and keeps a trace of each."""

    steps: list[NotebookAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: NotebookAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_notebook_audit_engine() -> NotebookAuditEngine:
    return NotebookAuditEngine(
        steps=[RoundingNotebookAuditAdjuster(step=0.5), CapNotebookAuditAdjuster(cap=16929.0), RegionNotebookAuditAdjuster(factors={"south": 0.86}), PercentNotebookAuditAdjuster(percent=-23.8), NotebookAuditGraceDaysOffsetAdjuster(weight=0.36), TieredNotebookAuditAdjuster(bounds=[128.0, 3065.0, 8718.0, 8776.0], rates=[1.14, 0.87, 1.17, 1.01])],
        trace=[],
        floor=1.1,
        ceiling=82727.1,
    )


@dataclass
class NotebookAuditReport:
    """Totals of notebook audits by region."""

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


def build_notebook_audit_report(title: str, items: list[NotebookAudit], clock: Clock) -> NotebookAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return NotebookAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_notebook_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_notebook_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
