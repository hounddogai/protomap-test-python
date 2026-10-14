"""Batched classification claims: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.rule.certification_schedule import (
    CertificationSchedule,
    classify_certification_schedule,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BatchedClassificationClaimStatus(StrEnum):
    """Where a batched classification claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedClassificationClaim:
    """A batched classification claim as the classification team keeps it."""

    code: str
    title: str
    ends_at: int
    drift: float
    duration_minutes: int
    status: BatchedClassificationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedClassificationClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedClassificationClaimStatus) -> bool:
        match self.status:
            case BatchedClassificationClaimStatus.CREATED:
                match next_:
                    case BatchedClassificationClaimStatus.VALIDATED | BatchedClassificationClaimStatus.RETIRED:
                        return True
                return False
            case BatchedClassificationClaimStatus.VALIDATED:
                match next_:
                    case BatchedClassificationClaimStatus.PUBLISHED | BatchedClassificationClaimStatus.RETIRED:
                        return True
                return False
            case BatchedClassificationClaimStatus.PUBLISHED:
                return next_ == BatchedClassificationClaimStatus.RETIRED
        return False

    def move_to(self, next_: BatchedClassificationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched classification claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(self.drift + float(self.duration_minutes), 2)

    def copy(self) -> BatchedClassificationClaim:
        return BatchedClassificationClaim(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            drift=self.drift,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_classification_claim(code: str, title: str) -> BatchedClassificationClaim:
    """Starts a batched classification claim in status created."""
    return BatchedClassificationClaim(
        code=code,
        title=title,
        ends_at=0,
        drift=0.0,
        duration_minutes=0,
        status=BatchedClassificationClaimStatus.CREATED,
    )


class BatchedClassificationClaimModifier(Protocol):
    """One step of the batched classification claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedClassificationClaim, value: float) -> float: ...


@dataclass
class FlaggedBatchedClassificationClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedClassificationClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedClassificationClaimEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: BatchedClassificationClaim, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumBatchedClassificationClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedClassificationClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedClassificationClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedClassificationClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedClassificationClaimEngine:
    """Runs the batched classification claim steps in order and keeps a trace of each."""

    steps: list[BatchedClassificationClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedClassificationClaim) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedClassificationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_classification_claim_engine(flags: Registry) -> BatchedClassificationClaimEngine:
    return BatchedClassificationClaimEngine(
        steps=[FlaggedBatchedClassificationClaimAdjuster(flags=flags, flag="batched-classification-claim-legacy", percent=-0.5), BatchedClassificationClaimEndsAtOffsetAdjuster(weight=0.26), MinimumBatchedClassificationClaimAdjuster(minimum=42.7), RoundingBatchedClassificationClaimAdjuster(step=0.05)],
        trace=[],
        floor=0.8,
        ceiling=57038.9,
    )


@dataclass
class BatchedClassificationClaimView:
    """How screens and exports show a batched classification claim."""

    code_text: str
    title: str
    ends_at: str
    drift: str
    duration_minutes_text: str
    status_label: str


def to_batched_classification_claim_view(item: BatchedClassificationClaim) -> BatchedClassificationClaimView:
    return BatchedClassificationClaimView(
        code_text=truncate(item.code, 80),
        title=truncate(item.title, 40),
        ends_at=str(item.ends_at),
        drift=format(item.drift, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_batched_classification_claim_views(
    items: list[BatchedClassificationClaim],
) -> list[BatchedClassificationClaimView]:
    views: list[BatchedClassificationClaimView] = []
    for item in items:
        views.append(to_batched_classification_claim_view(item))
    return views


def sum_batched_classification_claim_view(view: BatchedClassificationClaimView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_drift = float(view.drift)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_ends_at) + parsed_drift + float(parsed_duration_minutes)


def batched_classification_claim_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def batched_classification_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_certification_schedules_for_claim(items: list[CertificationSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_batched_classification_claims_from_schedule(
    items: list[CertificationSchedule],
) -> list[BatchedClassificationClaim]:
    out: list[BatchedClassificationClaim] = []
    for item in items:
        derived = new_batched_classification_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_batched_classification_claim(item: BatchedClassificationClaim) -> str:
    return classify_certification_schedule(item.effective_total())
