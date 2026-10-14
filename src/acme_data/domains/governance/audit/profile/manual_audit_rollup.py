"""Manual audit rollups: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.policy.audit_allocation import audit_allocation_weight
from acme_data.domains.governance.audit.policy.regional_audit_policy import RegionalAuditPolicy
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualAuditRollupStatus(StrEnum):
    """Where a manual audit rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualAuditRollup:
    """A manual audit rollup as the audit team keeps it."""

    code: str
    name: str
    threshold: float
    capacity: int
    retries: int
    feature_name: str
    revision: int
    dataset_id: str
    status: ManualAuditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAuditRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualAuditRollupStatus) -> bool:
        match self.status:
            case ManualAuditRollupStatus.PLANNED:
                return next_ == ManualAuditRollupStatus.COMPLETED or next_ == ManualAuditRollupStatus.CANCELLED
            case ManualAuditRollupStatus.SCHEDULED:
                match next_:
                    case ManualAuditRollupStatus.IN_PROGRESS | ManualAuditRollupStatus.CANCELLED:
                        return True
                return False
            case ManualAuditRollupStatus.IN_PROGRESS:
                return next_ == ManualAuditRollupStatus.COMPLETED
            case ManualAuditRollupStatus.COMPLETED:
                return next_ == ManualAuditRollupStatus.CANCELLED
        return False

    def move_to(self, next_: ManualAuditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual audit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.retries) * self.threshold, 2)

    def copy(self) -> ManualAuditRollup:
        return ManualAuditRollup(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            capacity=self.capacity,
            retries=self.retries,
            feature_name=self.feature_name,
            revision=self.revision,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_audit_rollup(code: str, name: str) -> ManualAuditRollup:
    """Starts a manual audit rollup in status planned."""
    return ManualAuditRollup(
        code=code,
        name=name,
        threshold=0.0,
        capacity=0,
        retries=0,
        feature_name="",
        revision=0,
        dataset_id="",
        status=ManualAuditRollupStatus.PLANNED,
    )


class ManualAuditRollupFactor(Protocol):
    """One step of the manual audit rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAuditRollup, value: float) -> float: ...


@dataclass
class TieredManualAuditRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualAuditRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualAuditRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualAuditRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameManualAuditRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualAuditRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualAuditRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualAuditRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualAuditRollupEngine:
    """Runs the manual audit rollup steps in order and keeps a trace of each."""

    steps: list[ManualAuditRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualAuditRollup) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ManualAuditRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_audit_rollup_engine(flags: Registry) -> ManualAuditRollupEngine:
    return ManualAuditRollupEngine(
        steps=[TieredManualAuditRollupAdjuster(bounds=[7458.0, 7987.0, 8894.0, 8924.0], rates=[1.19, 1.04, 0.88, 0.93]), RoundingManualAuditRollupAdjuster(step=0.5), NameManualAuditRollupAdjuster(factors={"retail": 1.07, "east": 0.89}), FlaggedManualAuditRollupAdjuster(flags=flags, flag="manual-audit-rollup-scheduled", percent=-4.3)],
        trace=[],
        floor=0.8,
        ceiling=1286.1,
    )


@dataclass
class ManualAuditRollupView:
    """How screens and exports show a manual audit rollup."""

    code: str
    name: str
    threshold: str
    capacity: str
    retries_text: str
    feature_name: str
    revision: str
    dataset_id: str
    status_label: str


def to_manual_audit_rollup_view(item: ManualAuditRollup) -> ManualAuditRollupView:
    return ManualAuditRollupView(
        code=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        capacity=str(item.capacity),
        retries_text=str(item.retries),
        feature_name=item.feature_name,
        revision=str(item.revision),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_audit_rollup_views(items: list[ManualAuditRollup]) -> list[ManualAuditRollupView]:
    views: list[ManualAuditRollupView] = []
    for item in items:
        views.append(to_manual_audit_rollup_view(item))
    return views


def sum_manual_audit_rollup_view(view: ManualAuditRollupView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_capacity = int(view.capacity)
    parsed_retries = int(view.retries_text)
    return parsed_threshold + float(parsed_capacity) + float(parsed_retries)


def manual_audit_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def manual_audit_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18469.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18469.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_audit_policies_for_rollup(items: list[RegionalAuditPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_audit_rollups_from_policy(items: list[RegionalAuditPolicy]) -> list[ManualAuditRollup]:
    out: list[ManualAuditRollup] = []
    for item in items:
        derived = new_manual_audit_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_manual_audit_rollup(item: ManualAuditRollup) -> float:
    return audit_allocation_weight(1, True)
