"""Analysis allocations: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_notice.adaptive_analysis_batch import (
    AdaptiveAnalysisBatch,
    classify_adaptive_analysis_batch,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisAllocationStatus(StrEnum):
    """Where a analysis allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AnalysisAllocation:
    """One analysis allocation, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    description: str
    bytes_scanned: int
    batch_size: int
    contact_email: str
    status: AnalysisAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AnalysisAllocationStatus) -> bool:
        match self.status:
            case AnalysisAllocationStatus.PLANNED:
                match next_:
                    case AnalysisAllocationStatus.SCHEDULED:
                        return True
                return False
            case AnalysisAllocationStatus.SCHEDULED:
                return next_ == AnalysisAllocationStatus.COMPLETED or next_ == AnalysisAllocationStatus.CANCELLED
            case AnalysisAllocationStatus.IN_PROGRESS:
                return next_ == AnalysisAllocationStatus.COMPLETED or next_ == AnalysisAllocationStatus.CANCELLED
            case AnalysisAllocationStatus.COMPLETED:
                return next_ == AnalysisAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: AnalysisAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'analysis allocation'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.bytes_scanned) - float(self.batch_size), 2)

    def copy(self) -> AnalysisAllocation:
        return AnalysisAllocation(
            code=self.code,
            label=self.label,
            active=self.active,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            batch_size=self.batch_size,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_analysis_allocation(code: str, label: str) -> AnalysisAllocation:
    """Starts a analysis allocation in status planned."""
    return AnalysisAllocation(
        code=code,
        label=label,
        active=False,
        description="",
        bytes_scanned=0,
        batch_size=0,
        contact_email="",
        status=AnalysisAllocationStatus.PLANNED,
    )


class AnalysisAllocationRule(Protocol):
    """A rule a analysis allocation must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisAllocation) -> list[str]: ...


@dataclass
class AnalysisAllocationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisAllocation) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class AnalysisAllocationAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: AnalysisAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is inconsistent"]
        return []


@dataclass
class AnalysisAllocationCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisAllocationRequiredLabelRule:
    message: str

    def check(self, item: AnalysisAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisAllocationValidator:
    """Runs every rule of a analysis allocation."""

    rules: list[AnalysisAllocationRule]

    def validate(self, item: AnalysisAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_allocation_validator() -> AnalysisAllocationValidator:
    return AnalysisAllocationValidator(
        rules=[AnalysisAllocationBatchSizeRangeRule(min=120, max=120), AnalysisAllocationAllowedDescriptionRule(allowed=["capped", "adaptive"]), AnalysisAllocationCodePrefixRule(prefix="REF"), AnalysisAllocationRequiredLabelRule(message="analysis allocation needs this field")],
    )


class AnalysisAllocationFactor(Protocol):
    """One step of the analysis allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisAllocation, value: float) -> float: ...


@dataclass
class PercentAnalysisAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAnalysisAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAnalysisAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelAnalysisAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AnalysisAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAnalysisAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AnalysisAllocationEngine:
    """Runs the analysis allocation steps in order and keeps a trace of each."""

    steps: list[AnalysisAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AnalysisAllocation) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_analysis_allocation_engine(flags: Registry) -> AnalysisAllocationEngine:
    return AnalysisAllocationEngine(
        steps=[PercentAnalysisAllocationAdjuster(percent=19.7), RoundingAnalysisAllocationAdjuster(step=1.0), TieredAnalysisAllocationAdjuster(bounds=[1970.0, 3768.0, 9532.0], rates=[0.89, 0.92, 1.04]), LabelAnalysisAllocationAdjuster(factors={"online": 0.87, "central": 0.74}), FlaggedAnalysisAllocationAdjuster(flags=flags, flag="analysis-allocation-pending", percent=6.4)],
        trace=[],
        floor=0.7,
        ceiling=97070.1,
    )


@dataclass
class AnalysisAllocationView:
    """How screens and exports show a analysis allocation."""

    code_text: str
    label: str
    active: str
    description: str
    bytes_scanned: str
    batch_size: str
    contact_email: str
    status_label: str


def to_analysis_allocation_view(item: AnalysisAllocation) -> AnalysisAllocationView:
    return AnalysisAllocationView(
        code_text=item.code,
        label=item.label,
        active=f"{item.active}",
        description=item.description,
        bytes_scanned=str(item.bytes_scanned),
        batch_size=str(item.batch_size),
        contact_email=truncate(item.contact_email, 80),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_allocation_views(items: list[AnalysisAllocation]) -> list[AnalysisAllocationView]:
    views: list[AnalysisAllocationView] = []
    for item in items:
        views.append(to_analysis_allocation_view(item))
    return views


def sum_analysis_allocation_view(view: AnalysisAllocationView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_bytes_scanned) + float(parsed_batch_size)


@dataclass
class AnalysisAllocationReport:
    """Totals of analysis allocations by label."""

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


def build_analysis_allocation_report(
    title: str,
    items: list[AnalysisAllocation],
    clock: Clock,
) -> AnalysisAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def analysis_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_analysis_batches_for_allocation(items: list[AdaptiveAnalysisBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_analysis_allocations_from_batch(items: list[AdaptiveAnalysisBatch]) -> list[AnalysisAllocation]:
    out: list[AnalysisAllocation] = []
    for item in items:
        derived = new_analysis_allocation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_analysis_allocation(item: AnalysisAllocation) -> str:
    return classify_adaptive_analysis_batch(item.projected_total())
