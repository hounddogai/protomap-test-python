"""Audit adjustments: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.scheduled_audit_review.adaptive_audit_manifest import (
    classify_adaptive_audit_manifest,
)
from acme_data.domains.governance.audit.scheduled_audit_review.pending_audit_review import PendingAuditReview
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AuditAdjustmentStatus(StrEnum):
    """Where a audit adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditAdjustment:
    """A audit adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    maximum: float
    sample_rate: float
    dataset_id: str
    threshold: float
    visible: bool
    priority: int
    created_at: int
    summary: str
    status: AuditAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditAdjustmentStatus) -> bool:
        match self.status:
            case AuditAdjustmentStatus.DRAFT:
                return next_ == AuditAdjustmentStatus.PENDING or next_ == AuditAdjustmentStatus.ACTIVE
            case AuditAdjustmentStatus.PENDING:
                match next_:
                    case AuditAdjustmentStatus.ACTIVE | AuditAdjustmentStatus.CLOSED:
                        return True
                return False
            case AuditAdjustmentStatus.ACTIVE:
                return next_ == AuditAdjustmentStatus.SUSPENDED or next_ == AuditAdjustmentStatus.CLOSED
            case AuditAdjustmentStatus.SUSPENDED:
                match next_:
                    case AuditAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(float(self.created_at) * self.threshold, 2)

    def copy(self) -> AuditAdjustment:
        return AuditAdjustment(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            threshold=self.threshold,
            visible=self.visible,
            priority=self.priority,
            created_at=self.created_at,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_adjustment(code: str, name: str) -> AuditAdjustment:
    """Starts a audit adjustment in status draft."""
    return AuditAdjustment(
        code=code,
        name=name,
        maximum=0.0,
        sample_rate=0.0,
        dataset_id="",
        threshold=0.0,
        visible=False,
        priority=0,
        created_at=0,
        summary="",
        status=AuditAdjustmentStatus.DRAFT,
    )


class AuditAdjustmentFactor(Protocol):
    """One step of the audit adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditAdjustment, value: float) -> float: ...


@dataclass
class PercentAuditAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAuditAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAuditAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAuditAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAuditAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditAdjustmentPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: AuditAdjustment, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class AuditAdjustmentEngine:
    """Runs the audit adjustment steps in order and keeps a trace of each."""

    steps: list[AuditAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AuditAdjustment) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_audit_adjustment_engine(flags: Registry) -> AuditAdjustmentEngine:
    return AuditAdjustmentEngine(
        steps=[PercentAuditAdjustmentAdjuster(percent=18.9), MinimumAuditAdjustmentAdjuster(minimum=3.5), TieredAuditAdjustmentAdjuster(bounds=[4672.0, 6839.0], rates=[0.95, 1.17]), RoundingAuditAdjustmentAdjuster(step=0.5), FlaggedAuditAdjustmentAdjuster(flags=flags, flag="audit-adjustment-fallback", percent=7.5), AuditAdjustmentPriorityOffsetAdjuster(weight=1.74)],
        trace=[],
        floor=2.2,
        ceiling=86026.8,
    )


def audit_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_audit_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_audit_reviews_for_adjustment(items: list[PendingAuditReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_audit_adjustments_from_review(items: list[PendingAuditReview]) -> list[AuditAdjustment]:
    out: list[AuditAdjustment] = []
    for item in items:
        derived = new_audit_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_audit_adjustment(item: AuditAdjustment) -> str:
    return classify_adaptive_audit_manifest(item.effective_load())
