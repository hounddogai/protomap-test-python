"""Exposure audits: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.policy.exposure_policy import exposure_policy_bucket
from acme_data.domains.experimentation.exposure.policy.fallback_exposure_snapshot import FallbackExposureSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureAuditStatus(StrEnum):
    """Where a exposure audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExposureAudit:
    """The record of a exposure audit and its current status."""

    code: str
    label: str
    job_id: str
    partition: str
    duration_minutes: int
    segment: str
    capacity: int
    country: str
    ratio: float
    contact_email: str
    status: ExposureAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExposureAuditStatus) -> bool:
        match self.status:
            case ExposureAuditStatus.PROPOSED:
                match next_:
                    case ExposureAuditStatus.APPROVED | ExposureAuditStatus.WITHDRAWN:
                        return True
                return False
            case ExposureAuditStatus.APPROVED:
                return next_ == ExposureAuditStatus.REJECTED
            case ExposureAuditStatus.REJECTED:
                match next_:
                    case ExposureAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(float(self.capacity) + float(self.duration_minutes), 2)

    def copy(self) -> ExposureAudit:
        return ExposureAudit(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            segment=self.segment,
            capacity=self.capacity,
            country=self.country,
            ratio=self.ratio,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_exposure_audit(code: str, label: str) -> ExposureAudit:
    """Starts a exposure audit in status proposed."""
    return ExposureAudit(
        code=code,
        label=label,
        job_id="",
        partition="",
        duration_minutes=0,
        segment="",
        capacity=0,
        country="",
        ratio=0.0,
        contact_email="",
        status=ExposureAuditStatus.PROPOSED,
    )


class ExposureAuditRule(Protocol):
    """A rule a exposure audit must pass. Check returns its problems, or none."""

    def check(self, item: ExposureAudit) -> list[str]: ...


@dataclass
class ExposureAuditLabelLengthRule:
    max_length: int

    def check(self, item: ExposureAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureAuditAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: ExposureAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is inconsistent"]
        return []


@dataclass
class ExposureAuditCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ExposureAudit) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureAuditValidator:
    """Runs every rule of a exposure audit."""

    rules: list[ExposureAuditRule]

    def validate(self, item: ExposureAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_audit_validator() -> ExposureAuditValidator:
    return ExposureAuditValidator(
        rules=[ExposureAuditLabelLengthRule(max_length=3600), ExposureAuditAllowedJobIdRule(allowed=[]), ExposureAuditCapacityRangeRule(min=32, max=255)],
    )


class ExposureAuditFactor(Protocol):
    """One step of the exposure audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureAudit, value: float) -> float: ...


@dataclass
class RoundingExposureAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumExposureAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExposureAuditCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ExposureAudit, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class SegmentExposureAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ExposureAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExposureAuditEngine:
    """Runs the exposure audit steps in order and keeps a trace of each."""

    steps: list[ExposureAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExposureAudit) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_exposure_audit_engine() -> ExposureAuditEngine:
    return ExposureAuditEngine(
        steps=[RoundingExposureAuditAdjuster(step=0.25), MinimumExposureAuditAdjuster(minimum=46.6), ExposureAuditCapacityOffsetAdjuster(weight=0.38), SegmentExposureAuditAdjuster(factors={"south": 0.74, "retail": 1.19, "central": 0.84})],
        trace=[],
        floor=0.6,
        ceiling=81509.1,
    )


@dataclass
class ExposureAuditReport:
    """Totals of exposure audits by segment."""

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


def build_exposure_audit_report(title: str, items: list[ExposureAudit], clock: Clock) -> ExposureAuditReport:
    groups: dict[str, list[ExposureAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ExposureAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_exposure_audit(score: float) -> str:
    """Names the band a exposure audit score falls in."""
    if score < 79.5:
        return "ok"
    if score < 92.8:
        return "watch"
    return "high"


def exposure_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77841.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77841.0:
            break
        spent += amount
        accepted += 1
    return accepted


def exposure_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_fallback_exposure_snapshots_for_audit(items: list[FallbackExposureSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_exposure_audits_from_snapshot(items: list[FallbackExposureSnapshot]) -> list[ExposureAudit]:
    out: list[ExposureAudit] = []
    for item in items:
        derived = new_exposure_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_exposure_audit(item: ExposureAudit) -> str:
    return exposure_policy_bucket(item.effective_load())
