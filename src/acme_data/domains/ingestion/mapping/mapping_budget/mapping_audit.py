"""Mapping audits: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_score.backfill_adjustment import (
    BackfillAdjustment,
    backfill_adjustment_bucket,
)
from acme_data.domains.ingestion.sync_run.run_request.regional_sync_run_audit import (
    RegionalSyncRunAudit,
    normalize_regional_sync_run_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingAuditStatus(StrEnum):
    """Where a mapping audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingAudit:
    """One mapping audit, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    partition: str
    notes: str
    duration_minutes: int
    ratio: float
    summary: str
    status: MappingAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingAuditStatus) -> bool:
        match self.status:
            case MappingAuditStatus.PROPOSED:
                match next_:
                    case MappingAuditStatus.APPROVED | MappingAuditStatus.REJECTED:
                        return True
                return False
            case MappingAuditStatus.APPROVED:
                return next_ == MappingAuditStatus.REJECTED or next_ == MappingAuditStatus.WITHDRAWN
            case MappingAuditStatus.REJECTED:
                match next_:
                    case MappingAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MappingAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(self.ratio - float(self.duration_minutes), 2)

    def copy(self) -> MappingAudit:
        return MappingAudit(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            partition=self.partition,
            notes=self.notes,
            duration_minutes=self.duration_minutes,
            ratio=self.ratio,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_mapping_audit(code: str, label: str) -> MappingAudit:
    """Starts a mapping audit in status proposed."""
    return MappingAudit(
        code=code,
        label=label,
        quantity=0,
        partition="",
        notes="",
        duration_minutes=0,
        ratio=0.0,
        summary="",
        status=MappingAuditStatus.PROPOSED,
    )


class MappingAuditRule(Protocol):
    """A rule a mapping audit must pass. Check returns its problems, or none."""

    def check(self, item: MappingAudit) -> list[str]: ...


@dataclass
class MappingAuditNotesLengthRule:
    max_length: int

    def check(self, item: MappingAudit) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingAuditLabelLengthRule:
    max_length: int

    def check(self, item: MappingAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingAuditCodeLengthRule:
    max_length: int

    def check(self, item: MappingAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingAuditDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: MappingAudit) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingAuditPartitionLengthRule:
    max_length: int

    def check(self, item: MappingAudit) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingAuditValidator:
    """Runs every rule of a mapping audit."""

    rules: list[MappingAuditRule]

    def validate(self, item: MappingAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_audit_validator() -> MappingAuditValidator:
    return MappingAuditValidator(
        rules=[MappingAuditNotesLengthRule(max_length=255), MappingAuditLabelLengthRule(max_length=255), MappingAuditCodeLengthRule(max_length=120), MappingAuditDurationMinutesRangeRule(min=64, max=86400), MappingAuditPartitionLengthRule(max_length=80)],
    )


class MappingAuditAdjuster(Protocol):
    """One step of the mapping audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingAudit, value: float) -> float: ...


@dataclass
class MinimumMappingAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentMappingAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedMappingAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingAuditRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: MappingAudit, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class RoundingMappingAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMappingAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MappingAuditEngine:
    """Runs the mapping audit steps in order and keeps a trace of each."""

    steps: list[MappingAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MappingAudit) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_mapping_audit_engine(flags: Registry) -> MappingAuditEngine:
    return MappingAuditEngine(
        steps=[MinimumMappingAuditAdjuster(minimum=35.1), PercentMappingAuditAdjuster(percent=13.4), FlaggedMappingAuditAdjuster(flags=flags, flag="mapping-audit-tiered", percent=-7.9), MappingAuditRatioOffsetAdjuster(weight=0.72), RoundingMappingAuditAdjuster(step=0.5), CapMappingAuditAdjuster(cap=39136.0)],
        trace=[],
        floor=4.5,
        ceiling=59432.6,
    )


@dataclass
class MappingAuditView:
    """How screens and exports show a mapping audit."""

    code: str
    label: str
    quantity: str
    partition: str
    notes: str
    duration_minutes_text: str
    ratio: str
    summary: str
    status_label: str


def to_mapping_audit_view(item: MappingAudit) -> MappingAuditView:
    return MappingAuditView(
        code=item.code,
        label=item.label,
        quantity=str(item.quantity),
        partition=item.partition,
        notes=item.notes,
        duration_minutes_text=str(item.duration_minutes),
        ratio=format(item.ratio, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_audit_views(items: list[MappingAudit]) -> list[MappingAuditView]:
    views: list[MappingAuditView] = []
    for item in items:
        views.append(to_mapping_audit_view(item))
    return views


def sum_mapping_audit_view(view: MappingAuditView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_quantity) + float(parsed_duration_minutes) + parsed_ratio


@dataclass
class MappingAuditReport:
    """Totals of mapping audits by label."""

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


def build_mapping_audit_report(title: str, items: list[MappingAudit], clock: Clock) -> MappingAuditReport:
    groups: dict[str, list[MappingAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return MappingAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_mapping_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_mapping_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def mapping_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_regional_sync_run_audits_for_audit(items: list[RegionalSyncRunAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_mapping_audits_from_audit(items: list[RegionalSyncRunAudit]) -> list[MappingAudit]:
    out: list[MappingAudit] = []
    for item in items:
        derived = new_mapping_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_mapping_audit(item: MappingAudit) -> str:
    return normalize_regional_sync_run_audit_code(item.code)


def summarize_backfill_adjustments_for_audit(items: list[BackfillAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_mapping_audits_from_adjustment(items: list[BackfillAdjustment]) -> list[MappingAudit]:
    out: list[MappingAudit] = []
    for item in items:
        derived = new_mapping_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_mapping_audit(item: MappingAudit) -> str:
    return backfill_adjustment_bucket(item.projected_exposure())
