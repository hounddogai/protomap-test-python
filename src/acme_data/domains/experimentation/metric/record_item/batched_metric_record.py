"""Batched metric records: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedMetricRecordStatus(StrEnum):
    """Where a batched metric record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedMetricRecord:
    """The record of a batched metric record and its current status."""

    code: str
    name: str
    null_ratio: float
    contact_email: str
    feature_name: str
    duration_minutes: int
    freshness_hours: int
    status: BatchedMetricRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMetricRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedMetricRecordStatus) -> bool:
        match self.status:
            case BatchedMetricRecordStatus.DRAFT:
                match next_:
                    case BatchedMetricRecordStatus.ACTIVE | BatchedMetricRecordStatus.CLOSED:
                        return True
                return False
            case BatchedMetricRecordStatus.PENDING:
                match next_:
                    case BatchedMetricRecordStatus.ACTIVE | BatchedMetricRecordStatus.SUSPENDED:
                        return True
                return False
            case BatchedMetricRecordStatus.ACTIVE:
                match next_:
                    case BatchedMetricRecordStatus.SUSPENDED | BatchedMetricRecordStatus.CLOSED:
                        return True
                return False
            case BatchedMetricRecordStatus.SUSPENDED:
                return next_ == BatchedMetricRecordStatus.CLOSED
        return False

    def move_to(self, next_: BatchedMetricRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched metric record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched metric record'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.null_ratio * float(self.duration_minutes), 2)

    def copy(self) -> BatchedMetricRecord:
        return BatchedMetricRecord(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            contact_email=self.contact_email,
            feature_name=self.feature_name,
            duration_minutes=self.duration_minutes,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_metric_record(code: str, name: str) -> BatchedMetricRecord:
    """Starts a batched metric record in status draft."""
    return BatchedMetricRecord(
        code=code,
        name=name,
        null_ratio=0.0,
        contact_email="",
        feature_name="",
        duration_minutes=0,
        freshness_hours=0,
        status=BatchedMetricRecordStatus.DRAFT,
    )


class BatchedMetricRecordRule(Protocol):
    """A rule a batched metric record must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMetricRecord) -> list[str]: ...


@dataclass
class BatchedMetricRecordNameLengthRule:
    max_length: int

    def check(self, item: BatchedMetricRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMetricRecordCodeLengthRule:
    max_length: int

    def check(self, item: BatchedMetricRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMetricRecordRequiredContactEmailRule:
    message: str

    def check(self, item: BatchedMetricRecord) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMetricRecordRequiredNameRule:
    message: str

    def check(self, item: BatchedMetricRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMetricRecordValidator:
    """Runs every rule of a batched metric record."""

    rules: list[BatchedMetricRecordRule]

    def validate(self, item: BatchedMetricRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedMetricRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMetricRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_metric_record_validator() -> BatchedMetricRecordValidator:
    return BatchedMetricRecordValidator(
        rules=[BatchedMetricRecordNameLengthRule(max_length=64), BatchedMetricRecordCodeLengthRule(max_length=255), BatchedMetricRecordRequiredContactEmailRule(message="batched metric record needs an entry"), BatchedMetricRecordRequiredNameRule(message="batched metric record needs this field")],
    )


class BatchedMetricRecordAdjuster(Protocol):
    """One step of the batched metric record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMetricRecord, value: float) -> float: ...


@dataclass
class RoundingBatchedMetricRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedMetricRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedMetricRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedMetricRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedMetricRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedMetricRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedMetricRecordEngine:
    """Runs the batched metric record steps in order and keeps a trace of each."""

    steps: list[BatchedMetricRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedMetricRecord) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[BatchedMetricRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_metric_record_engine() -> BatchedMetricRecordEngine:
    return BatchedMetricRecordEngine(
        steps=[RoundingBatchedMetricRecordAdjuster(step=0.25), CapBatchedMetricRecordAdjuster(cap=9516.0), TieredBatchedMetricRecordAdjuster(bounds=[1135.0, 6656.0, 7328.0, 9095.0], rates=[1.07, 1.19, 0.9, 1.08])],
        trace=[],
        floor=3.1,
        ceiling=19992.7,
    )


def batched_metric_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66502.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66502.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_metric_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_batched_metric_record(score: float) -> str:
    """Names the band a batched metric record score falls in."""
    if score < 7.6:
        return "minimal"
    if score < 54.1:
        return "low"
    if score < 66.2:
        return "high"
    if score < 83.3:
        return "medium"
    return "ok"


def batched_metric_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
