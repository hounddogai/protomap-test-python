"""Batched classification profiles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class BatchedClassificationProfileStatus(StrEnum):
    """Where a batched classification profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedClassificationProfile:
    """A batched classification profile. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    limit: int
    updated_at: int
    ends_at: int
    dataset_id: str
    status: BatchedClassificationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedClassificationProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedClassificationProfileStatus) -> bool:
        match self.status:
            case BatchedClassificationProfileStatus.NEW:
                return next_ == BatchedClassificationProfileStatus.RUNNING
            case BatchedClassificationProfileStatus.QUEUED:
                return next_ == BatchedClassificationProfileStatus.DONE or next_ == BatchedClassificationProfileStatus.FAILED
            case BatchedClassificationProfileStatus.RUNNING:
                match next_:
                    case BatchedClassificationProfileStatus.DONE | BatchedClassificationProfileStatus.FAILED:
                        return True
                return False
            case BatchedClassificationProfileStatus.DONE:
                match next_:
                    case BatchedClassificationProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedClassificationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched classification profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.ends_at) + float(self.limit), 2)

    def copy(self) -> BatchedClassificationProfile:
        return BatchedClassificationProfile(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            limit=self.limit,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_classification_profile(code: str, label: str) -> BatchedClassificationProfile:
    """Starts a batched classification profile in status new."""
    return BatchedClassificationProfile(
        code=code,
        label=label,
        schema_version=0,
        limit=0,
        updated_at=0,
        ends_at=0,
        dataset_id="",
        status=BatchedClassificationProfileStatus.NEW,
    )


class BatchedClassificationProfileRule(Protocol):
    """A rule a batched classification profile must pass. Check returns its problems, or none."""

    def check(self, item: BatchedClassificationProfile) -> list[str]: ...


@dataclass
class BatchedClassificationProfileEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedClassificationProfile) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedClassificationProfileLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedClassificationProfile) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class BatchedClassificationProfileDatasetIdLengthRule:
    max_length: int

    def check(self, item: BatchedClassificationProfile) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedClassificationProfileSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedClassificationProfile) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class BatchedClassificationProfileValidator:
    """Runs every rule of a batched classification profile."""

    rules: list[BatchedClassificationProfileRule]

    def validate(self, item: BatchedClassificationProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedClassificationProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedClassificationProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_classification_profile_validator() -> BatchedClassificationProfileValidator:
    return BatchedClassificationProfileValidator(
        rules=[BatchedClassificationProfileEndsAtRangeRule(min=255, max=86400), BatchedClassificationProfileLimitRangeRule(min=64, max=120), BatchedClassificationProfileDatasetIdLengthRule(max_length=16), BatchedClassificationProfileSchemaVersionRangeRule(min=16, max=16)],
    )


class BatchedClassificationProfileFactor(Protocol):
    """One step of the batched classification profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedClassificationProfile, value: float) -> float: ...


@dataclass
class CapBatchedClassificationProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedClassificationProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedClassificationProfileUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: BatchedClassificationProfile, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class PercentBatchedClassificationProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedClassificationProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBatchedClassificationProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedClassificationProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedClassificationProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedClassificationProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedClassificationProfileEngine:
    """Runs the batched classification profile steps in order and keeps a trace of each."""

    steps: list[BatchedClassificationProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedClassificationProfile) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[BatchedClassificationProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_classification_profile_engine(flags: Registry) -> BatchedClassificationProfileEngine:
    return BatchedClassificationProfileEngine(
        steps=[CapBatchedClassificationProfileAdjuster(cap=20559.0), BatchedClassificationProfileUpdatedAtOffsetAdjuster(weight=0.98), PercentBatchedClassificationProfileAdjuster(percent=-9.9), FlaggedBatchedClassificationProfileAdjuster(flags=flags, flag="batched-classification-profile-scheduled", percent=6.9), TieredBatchedClassificationProfileAdjuster(bounds=[8558.0, 8965.0, 9620.0], rates=[1.03, 0.82, 1.18])],
        trace=[],
        floor=3.1,
        ceiling=30920.3,
    )


def classify_batched_classification_profile(score: float) -> str:
    """Names the band a batched classification profile score falls in."""
    if score < 34.5:
        return "low"
    if score < 74.9:
        return "critical"
    if score < 83.6:
        return "high"
    return "ok"


def normalize_batched_classification_profile_code(code: str) -> str:
    """Puts a batched classification profile code in its canonical BCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCP-"):
        return clean
    return f"BCP-{clean.replace(' ', '-')}"
