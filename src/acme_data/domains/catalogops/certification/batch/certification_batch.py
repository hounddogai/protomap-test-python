"""Certification batches: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.allocation.batched_classification_claim import (
    BatchedClassificationClaim,
)
from acme_data.domains.catalogops.classification.allocation.fallback_classification_window import (
    fallback_classification_window_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CertificationBatchStatus(StrEnum):
    """Where a certification batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationBatch:
    """A certification batch as the certification team keeps it."""

    code: str
    title: str
    row_count: int
    attributes: dict[str, str]
    external_ref: str
    summary: str
    checksum: str
    bytes_scanned: int
    null_ratio: float
    window_days: int
    timezone: str
    status: CertificationBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationBatchStatus) -> bool:
        match self.status:
            case CertificationBatchStatus.PLANNED:
                match next_:
                    case CertificationBatchStatus.COMPLETED | CertificationBatchStatus.CANCELLED:
                        return True
                return False
            case CertificationBatchStatus.SCHEDULED:
                match next_:
                    case CertificationBatchStatus.COMPLETED:
                        return True
                return False
            case CertificationBatchStatus.IN_PROGRESS:
                return next_ == CertificationBatchStatus.COMPLETED or next_ == CertificationBatchStatus.CANCELLED
            case CertificationBatchStatus.COMPLETED:
                match next_:
                    case CertificationBatchStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.window_days) + self.null_ratio, 2)

    def copy(self) -> CertificationBatch:
        return CertificationBatch(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            attributes=self.attributes,
            external_ref=self.external_ref,
            summary=self.summary,
            checksum=self.checksum,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_certification_batch(code: str, title: str) -> CertificationBatch:
    """Starts a certification batch in status planned."""
    return CertificationBatch(
        code=code,
        title=title,
        row_count=0,
        attributes={},
        external_ref="",
        summary="",
        checksum="",
        bytes_scanned=0,
        null_ratio=0.0,
        window_days=0,
        timezone="",
        status=CertificationBatchStatus.PLANNED,
    )


class CertificationBatchRule(Protocol):
    """A rule a certification batch must pass. Check returns its problems, or none."""

    def check(self, item: CertificationBatch) -> list[str]: ...


@dataclass
class CertificationBatchRequiredSummaryRule:
    message: str

    def check(self, item: CertificationBatch) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationBatchRequiredExternalRefRule:
    message: str

    def check(self, item: CertificationBatch) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationBatchBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CertificationBatch) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationBatchValidator:
    """Runs every rule of a certification batch."""

    rules: list[CertificationBatchRule]

    def validate(self, item: CertificationBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_batch_validator() -> CertificationBatchValidator:
    return CertificationBatchValidator(
        rules=[CertificationBatchRequiredSummaryRule(message="certification batch needs this field"), CertificationBatchRequiredExternalRefRule(message="certification batch needs a value"), CertificationBatchBytesScannedRangeRule(min=16, max=80)],
    )


class CertificationBatchFactor(Protocol):
    """One step of the certification batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationBatch, value: float) -> float: ...


@dataclass
class FlaggedCertificationBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationBatchNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: CertificationBatch, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class CapCertificationBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCertificationBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCertificationBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCertificationBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationBatchEngine:
    """Runs the certification batch steps in order and keeps a trace of each."""

    steps: list[CertificationBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationBatch) -> float:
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

    def evaluate_all(self, items: list[CertificationBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_batch_engine(flags: Registry) -> CertificationBatchEngine:
    return CertificationBatchEngine(
        steps=[FlaggedCertificationBatchAdjuster(flags=flags, flag="certification-batch-seasonal", percent=-0.9), CertificationBatchNullRatioOffsetAdjuster(weight=2.0), CapCertificationBatchAdjuster(cap=26714.0), TieredCertificationBatchAdjuster(bounds=[3317.0, 4137.0], rates=[1.12, 0.86]), MinimumCertificationBatchAdjuster(minimum=15.3), RoundingCertificationBatchAdjuster(step=0.05)],
        trace=[],
        floor=0.2,
        ceiling=56291.6,
    )


def merge_certification_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def certification_batch_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def certification_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7839.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7839.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_classification_claims_for_batch(items: list[BatchedClassificationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_certification_batches_from_claim(items: list[BatchedClassificationClaim]) -> list[CertificationBatch]:
    out: list[CertificationBatch] = []
    for item in items:
        derived = new_certification_batch(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_certification_batch(item: CertificationBatch) -> str:
    return fallback_classification_window_bucket(item.adjusted_exposure())
