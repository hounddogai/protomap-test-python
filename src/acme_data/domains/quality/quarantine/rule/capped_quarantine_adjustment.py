"""Capped quarantine adjustments: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.mapping.capped_check_run_draft import (
    CappedCheckRunDraft,
    capped_check_run_draft_weight,
)
from acme_data.domains.quality.incident.allocation.pending_incident_allocation import PendingIncidentAllocation
from acme_data.domains.quality.incident.allocation.weighted_incident_estimate import (
    classify_weighted_incident_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedQuarantineAdjustmentStatus(StrEnum):
    """Where a capped quarantine adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedQuarantineAdjustment:
    """One capped quarantine adjustment, with what the planners need to act on it."""

    code: str
    title: str
    sequence: int
    partition: str
    owner_id: str
    quantity: int
    region: str
    maximum: float
    column: str
    discount: float
    status: CappedQuarantineAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQuarantineAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedQuarantineAdjustmentStatus) -> bool:
        match self.status:
            case CappedQuarantineAdjustmentStatus.OPEN:
                return next_ == CappedQuarantineAdjustmentStatus.ARCHIVED
            case CappedQuarantineAdjustmentStatus.IN_REVIEW:
                match next_:
                    case CappedQuarantineAdjustmentStatus.REOPENED | CappedQuarantineAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case CappedQuarantineAdjustmentStatus.RESOLVED:
                return next_ == CappedQuarantineAdjustmentStatus.REOPENED or next_ == CappedQuarantineAdjustmentStatus.ARCHIVED
            case CappedQuarantineAdjustmentStatus.REOPENED:
                return next_ == CappedQuarantineAdjustmentStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedQuarantineAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped quarantine adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped quarantine adjustment'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.discount + self.maximum, 2)

    def copy(self) -> CappedQuarantineAdjustment:
        return CappedQuarantineAdjustment(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            partition=self.partition,
            owner_id=self.owner_id,
            quantity=self.quantity,
            region=self.region,
            maximum=self.maximum,
            column=self.column,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_quarantine_adjustment(code: str, title: str) -> CappedQuarantineAdjustment:
    """Starts a capped quarantine adjustment in status open."""
    return CappedQuarantineAdjustment(
        code=code,
        title=title,
        sequence=0,
        partition="",
        owner_id="",
        quantity=0,
        region="",
        maximum=0.0,
        column="",
        discount=0.0,
        status=CappedQuarantineAdjustmentStatus.OPEN,
    )


class CappedQuarantineAdjustmentRule(Protocol):
    """A rule a capped quarantine adjustment must pass. Check returns its problems, or none."""

    def check(self, item: CappedQuarantineAdjustment) -> list[str]: ...


@dataclass
class CappedQuarantineAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: CappedQuarantineAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQuarantineAdjustmentPartitionLengthRule:
    max_length: int

    def check(self, item: CappedQuarantineAdjustment) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQuarantineAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: CappedQuarantineAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQuarantineAdjustmentValidator:
    """Runs every rule of a capped quarantine adjustment."""

    rules: list[CappedQuarantineAdjustmentRule]

    def validate(self, item: CappedQuarantineAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedQuarantineAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQuarantineAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_quarantine_adjustment_validator() -> CappedQuarantineAdjustmentValidator:
    return CappedQuarantineAdjustmentValidator(
        rules=[CappedQuarantineAdjustmentRequiredCodeRule(message="capped quarantine adjustment needs a value"), CappedQuarantineAdjustmentPartitionLengthRule(max_length=80), CappedQuarantineAdjustmentTitleLengthRule(max_length=3600)],
    )


class CappedQuarantineAdjustmentAdjuster(Protocol):
    """One step of the capped quarantine adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQuarantineAdjustment, value: float) -> float: ...


@dataclass
class PercentCappedQuarantineAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedQuarantineAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedQuarantineAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedQuarantineAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCappedQuarantineAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedQuarantineAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedQuarantineAdjustmentEngine:
    """Runs the capped quarantine adjustment steps in order and keeps a trace of each."""

    steps: list[CappedQuarantineAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedQuarantineAdjustment) -> float:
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

    def evaluate_all(self, items: list[CappedQuarantineAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_quarantine_adjustment_engine(flags: Registry) -> CappedQuarantineAdjustmentEngine:
    return CappedQuarantineAdjustmentEngine(
        steps=[PercentCappedQuarantineAdjustmentAdjuster(percent=10.4), MinimumCappedQuarantineAdjustmentAdjuster(minimum=47.5), FlaggedCappedQuarantineAdjustmentAdjuster(flags=flags, flag="capped-quarantine-adjustment-batched", percent=8.3)],
        trace=[],
        floor=3.4,
        ceiling=67554.0,
    )


@dataclass
class CappedQuarantineAdjustmentView:
    """How screens and exports show a capped quarantine adjustment."""

    code_text: str
    title_text: str
    sequence: str
    partition: str
    owner_id: str
    quantity: str
    region: str
    maximum_text: str
    column_text: str
    discount_text: str
    status_label: str


def to_capped_quarantine_adjustment_view(item: CappedQuarantineAdjustment) -> CappedQuarantineAdjustmentView:
    return CappedQuarantineAdjustmentView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        sequence=str(item.sequence),
        partition=item.partition,
        owner_id=truncate(item.owner_id, 40),
        quantity=str(item.quantity),
        region=item.region,
        maximum_text=format(item.maximum, ".2f"),
        column_text=item.column,
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_quarantine_adjustment_views(
    items: list[CappedQuarantineAdjustment],
) -> list[CappedQuarantineAdjustmentView]:
    views: list[CappedQuarantineAdjustmentView] = []
    for item in items:
        views.append(to_capped_quarantine_adjustment_view(item))
    return views


def sum_capped_quarantine_adjustment_view(view: CappedQuarantineAdjustmentView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_quantity = int(view.quantity)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_sequence) + float(parsed_quantity) + parsed_maximum


@dataclass
class CappedQuarantineAdjustmentReport:
    """Totals of capped quarantine adjustments by region."""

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


def build_capped_quarantine_adjustment_report(
    title: str,
    items: list[CappedQuarantineAdjustment],
    clock: Clock,
) -> CappedQuarantineAdjustmentReport:
    groups: dict[str, list[CappedQuarantineAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedQuarantineAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return CappedQuarantineAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_quarantine_adjustment(score: float) -> str:
    """Names the band a capped quarantine adjustment score falls in."""
    if score < 63.9:
        return "watch"
    if score < 100.0:
        return "low"
    return "high"


def normalize_capped_quarantine_adjustment_code(code: str) -> str:
    """Puts a capped quarantine adjustment code in its canonical CQA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CQA-"):
        return clean
    return f"CQA-{clean.replace(' ', '-')}"


def probe_capped_quarantine_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-quarantine-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_quarantine_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_incident_allocations_for_adjustment(
    items: list[PendingIncidentAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_capped_quarantine_adjustments_from_allocation(
    items: list[PendingIncidentAllocation],
) -> list[CappedQuarantineAdjustment]:
    out: list[CappedQuarantineAdjustment] = []
    for item in items:
        derived = new_capped_quarantine_adjustment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_capped_quarantine_adjustment(item: CappedQuarantineAdjustment) -> str:
    return classify_weighted_incident_estimate(item.adjusted_value())


def summarize_capped_check_run_drafts_for_adjustment(items: list[CappedCheckRunDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_capped_quarantine_adjustments_from_draft(
    items: list[CappedCheckRunDraft],
) -> list[CappedQuarantineAdjustment]:
    out: list[CappedQuarantineAdjustment] = []
    for item in items:
        derived = new_capped_quarantine_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_capped_quarantine_adjustment(item: CappedQuarantineAdjustment) -> float:
    return capped_check_run_draft_weight(3, True)
