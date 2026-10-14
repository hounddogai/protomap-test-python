"""Batched topic proposals: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.preference.adaptive_partition_plan_manifest import (
    AdaptivePartitionPlanManifest,
)
from acme_data.domains.streaming.partition_plan.preference.scheduled_partition_plan_preference import (
    classify_scheduled_partition_plan_preference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedTopicProposalStatus(StrEnum):
    """Where a batched topic proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedTopicProposal:
    """A batched topic proposal. Its code is unique within a tenant."""

    code: str
    name: str
    reviewer: str
    label: str
    tags: list[str]
    drift: float
    ratio: float
    weight: float
    unit: str
    minimum: float
    status: BatchedTopicProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTopicProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedTopicProposalStatus) -> bool:
        match self.status:
            case BatchedTopicProposalStatus.DRAFT:
                return next_ == BatchedTopicProposalStatus.PENDING or next_ == BatchedTopicProposalStatus.ACTIVE
            case BatchedTopicProposalStatus.PENDING:
                return next_ == BatchedTopicProposalStatus.ACTIVE
            case BatchedTopicProposalStatus.ACTIVE:
                match next_:
                    case BatchedTopicProposalStatus.SUSPENDED:
                        return True
                return False
            case BatchedTopicProposalStatus.SUSPENDED:
                return next_ == BatchedTopicProposalStatus.CLOSED
        return False

    def move_to(self, next_: BatchedTopicProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched topic proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.minimum - self.weight, 2)

    def copy(self) -> BatchedTopicProposal:
        return BatchedTopicProposal(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            label=self.label,
            tags=self.tags,
            drift=self.drift,
            ratio=self.ratio,
            weight=self.weight,
            unit=self.unit,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_topic_proposal(code: str, name: str) -> BatchedTopicProposal:
    """Starts a batched topic proposal in status draft."""
    return BatchedTopicProposal(
        code=code,
        name=name,
        reviewer="",
        label="",
        tags=[],
        drift=0.0,
        ratio=0.0,
        weight=0.0,
        unit="",
        minimum=0.0,
        status=BatchedTopicProposalStatus.DRAFT,
    )


class BatchedTopicProposalRule(Protocol):
    """A rule a batched topic proposal must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTopicProposal) -> list[str]: ...


@dataclass
class BatchedTopicProposalRequiredCodeRule:
    message: str

    def check(self, item: BatchedTopicProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTopicProposalRequiredLabelRule:
    message: str

    def check(self, item: BatchedTopicProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTopicProposalRequiredNameRule:
    message: str

    def check(self, item: BatchedTopicProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTopicProposalValidator:
    """Runs every rule of a batched topic proposal."""

    rules: list[BatchedTopicProposalRule]

    def validate(self, item: BatchedTopicProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedTopicProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTopicProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_topic_proposal_validator() -> BatchedTopicProposalValidator:
    return BatchedTopicProposalValidator(
        rules=[BatchedTopicProposalRequiredCodeRule(message="batched topic proposal needs an entry"), BatchedTopicProposalRequiredLabelRule(message="batched topic proposal needs this field"), BatchedTopicProposalRequiredNameRule(message="batched topic proposal needs this field")],
    )


class BatchedTopicProposalModifier(Protocol):
    """One step of the batched topic proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedTopicProposal, value: float) -> float: ...


@dataclass
class CapBatchedTopicProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedTopicProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedTopicProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedTopicProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedTopicProposalWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: BatchedTopicProposal, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredBatchedTopicProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedTopicProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedTopicProposalEngine:
    """Runs the batched topic proposal steps in order and keeps a trace of each."""

    steps: list[BatchedTopicProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedTopicProposal) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedTopicProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_topic_proposal_engine() -> BatchedTopicProposalEngine:
    return BatchedTopicProposalEngine(
        steps=[CapBatchedTopicProposalAdjuster(cap=20369.0), RoundingBatchedTopicProposalAdjuster(step=0.5), BatchedTopicProposalWeightOffsetAdjuster(weight=1.86), TieredBatchedTopicProposalAdjuster(bounds=[3772.0, 5654.0, 8592.0, 9928.0], rates=[1.14, 1.06, 1.01, 1.13])],
        trace=[],
        floor=3.2,
        ceiling=81261.8,
    )


@dataclass
class BatchedTopicProposalView:
    """How screens and exports show a batched topic proposal."""

    code: str
    name_text: str
    reviewer_text: str
    label: str
    drift_text: str
    ratio_text: str
    weight: str
    unit: str
    minimum_text: str
    status_label: str


def to_batched_topic_proposal_view(item: BatchedTopicProposal) -> BatchedTopicProposalView:
    return BatchedTopicProposalView(
        code=truncate(item.code, 120),
        name_text=item.name,
        reviewer_text=truncate(item.reviewer, 80),
        label=item.label,
        drift_text=format(item.drift, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        weight=format(item.weight, ".2f"),
        unit=item.unit,
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_topic_proposal_views(items: list[BatchedTopicProposal]) -> list[BatchedTopicProposalView]:
    views: list[BatchedTopicProposalView] = []
    for item in items:
        views.append(to_batched_topic_proposal_view(item))
    return views


def sum_batched_topic_proposal_view(view: BatchedTopicProposalView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_ratio = float(view.ratio_text)
    parsed_weight = float(view.weight)
    return parsed_drift + parsed_ratio + parsed_weight


@dataclass
class BatchedTopicProposalReport:
    """Totals of batched topic proposals by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_batched_topic_proposal_report(
    title: str,
    items: list[BatchedTopicProposal],
    clock: Clock,
) -> BatchedTopicProposalReport:
    groups: dict[str, list[BatchedTopicProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedTopicProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return BatchedTopicProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_topic_proposal_code(code: str) -> str:
    """Puts a batched topic proposal code in its canonical BTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BTP-"):
        return clean
    return f"BTP-{clean.replace(' ', '-')}"


def classify_batched_topic_proposal(score: float) -> str:
    """Names the band a batched topic proposal score falls in."""
    if score < 23.4:
        return "low"
    if score < 29.1:
        return "ok"
    if score < 33.8:
        return "elevated"
    return "critical"


def batched_topic_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_adaptive_partition_plan_manifests_for_proposal(
    items: list[AdaptivePartitionPlanManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_batched_topic_proposals_from_manifest(
    items: list[AdaptivePartitionPlanManifest],
) -> list[BatchedTopicProposal]:
    out: list[BatchedTopicProposal] = []
    for item in items:
        derived = new_batched_topic_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_batched_topic_proposal(item: BatchedTopicProposal) -> str:
    return classify_scheduled_partition_plan_preference(item.effective_total())
