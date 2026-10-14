"""Batched guardrail mappings: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.variant_exception.rolling_variant_exception import (
    rolling_variant_exception_weight,
)
from acme_data.domains.experimentation.variant.variant_exception.variant_assignment import VariantAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedGuardrailMappingStatus(StrEnum):
    """Where a batched guardrail mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedGuardrailMapping:
    """A batched guardrail mapping as the guardrail team keeps it."""

    code: str
    label: str
    external_ref: str
    job_id: str
    feature_name: str
    minimum: float
    status: BatchedGuardrailMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedGuardrailMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedGuardrailMappingStatus) -> bool:
        match self.status:
            case BatchedGuardrailMappingStatus.IDLE:
                return next_ == BatchedGuardrailMappingStatus.DRAINING
            case BatchedGuardrailMappingStatus.WARMING:
                return next_ == BatchedGuardrailMappingStatus.DRAINING or next_ == BatchedGuardrailMappingStatus.STOPPED
            case BatchedGuardrailMappingStatus.READY:
                return next_ == BatchedGuardrailMappingStatus.DRAINING or next_ == BatchedGuardrailMappingStatus.STOPPED
            case BatchedGuardrailMappingStatus.DRAINING:
                match next_:
                    case BatchedGuardrailMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedGuardrailMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched guardrail mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched guardrail mapping'} {self.code}"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> BatchedGuardrailMapping:
        return BatchedGuardrailMapping(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            job_id=self.job_id,
            feature_name=self.feature_name,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_guardrail_mapping(code: str, label: str) -> BatchedGuardrailMapping:
    """Starts a batched guardrail mapping in status idle."""
    return BatchedGuardrailMapping(
        code=code,
        label=label,
        external_ref="",
        job_id="",
        feature_name="",
        minimum=0.0,
        status=BatchedGuardrailMappingStatus.IDLE,
    )


class BatchedGuardrailMappingModifier(Protocol):
    """One step of the batched guardrail mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedGuardrailMapping, value: float) -> float: ...


@dataclass
class BatchedGuardrailMappingMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: BatchedGuardrailMapping, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class PercentBatchedGuardrailMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedGuardrailMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedGuardrailMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedGuardrailMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelBatchedGuardrailMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedGuardrailMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedGuardrailMappingEngine:
    """Runs the batched guardrail mapping steps in order and keeps a trace of each."""

    steps: list[BatchedGuardrailMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedGuardrailMapping) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedGuardrailMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_guardrail_mapping_engine() -> BatchedGuardrailMappingEngine:
    return BatchedGuardrailMappingEngine(
        steps=[BatchedGuardrailMappingMinimumOffsetAdjuster(weight=1.04), PercentBatchedGuardrailMappingAdjuster(percent=-11.2), CapBatchedGuardrailMappingAdjuster(cap=25017.0), LabelBatchedGuardrailMappingAdjuster(factors={"retail": 0.79, "north": 1.32, "south": 0.82})],
        trace=[],
        floor=3.7,
        ceiling=31224.0,
    )


@dataclass
class BatchedGuardrailMappingView:
    """How screens and exports show a batched guardrail mapping."""

    code: str
    label: str
    external_ref: str
    job_id: str
    feature_name_text: str
    minimum: str
    status_label: str


def to_batched_guardrail_mapping_view(item: BatchedGuardrailMapping) -> BatchedGuardrailMappingView:
    return BatchedGuardrailMappingView(
        code=item.code,
        label=item.label,
        external_ref=truncate(item.external_ref, 64),
        job_id=item.job_id,
        feature_name_text=item.feature_name,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_guardrail_mapping_views(items: list[BatchedGuardrailMapping]) -> list[BatchedGuardrailMappingView]:
    views: list[BatchedGuardrailMappingView] = []
    for item in items:
        views.append(to_batched_guardrail_mapping_view(item))
    return views


def sum_batched_guardrail_mapping_view(view: BatchedGuardrailMappingView) -> float:
    parsed_minimum = float(view.minimum)
    return parsed_minimum


@dataclass
class BatchedGuardrailMappingReport:
    """Totals of batched guardrail mappings by label."""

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


def build_batched_guardrail_mapping_report(
    title: str,
    items: list[BatchedGuardrailMapping],
    clock: Clock,
) -> BatchedGuardrailMappingReport:
    groups: dict[str, list[BatchedGuardrailMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedGuardrailMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedGuardrailMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_guardrail_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14661.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14661.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_guardrail_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_batched_guardrail_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-guardrail-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_guardrail_mapping_code(code: str) -> str:
    """Puts a batched guardrail mapping code in its canonical BGM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BGM-"):
        return clean
    return f"BGM-{clean.replace(' ', '-')}"


def summarize_variant_assignments_for_mapping(items: list[VariantAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_batched_guardrail_mappings_from_assignment(
    items: list[VariantAssignment],
) -> list[BatchedGuardrailMapping]:
    out: list[BatchedGuardrailMapping] = []
    for item in items:
        derived = new_batched_guardrail_mapping(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_batched_guardrail_mapping(item: BatchedGuardrailMapping) -> float:
    return rolling_variant_exception_weight(4, True)
