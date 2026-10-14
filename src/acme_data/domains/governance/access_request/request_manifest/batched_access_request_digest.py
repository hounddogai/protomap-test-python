"""Batched access request digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedAccessRequestDigestStatus(StrEnum):
    """Where a batched access request digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedAccessRequestDigest:
    """A batched access request digest. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    phone: str
    column: str
    updated_at: int
    category: str
    ceiling: float
    batch_size: int
    country: str
    status: BatchedAccessRequestDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAccessRequestDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedAccessRequestDigestStatus) -> bool:
        match self.status:
            case BatchedAccessRequestDigestStatus.IDLE:
                match next_:
                    case BatchedAccessRequestDigestStatus.WARMING | BatchedAccessRequestDigestStatus.DRAINING:
                        return True
                return False
            case BatchedAccessRequestDigestStatus.WARMING:
                match next_:
                    case BatchedAccessRequestDigestStatus.DRAINING | BatchedAccessRequestDigestStatus.STOPPED:
                        return True
                return False
            case BatchedAccessRequestDigestStatus.READY:
                return next_ == BatchedAccessRequestDigestStatus.DRAINING or next_ == BatchedAccessRequestDigestStatus.STOPPED
            case BatchedAccessRequestDigestStatus.DRAINING:
                return next_ == BatchedAccessRequestDigestStatus.STOPPED
        return False

    def move_to(self, next_: BatchedAccessRequestDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched access request digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'batched access request digest'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) + self.ceiling, 2)

    def copy(self) -> BatchedAccessRequestDigest:
        return BatchedAccessRequestDigest(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            phone=self.phone,
            column=self.column,
            updated_at=self.updated_at,
            category=self.category,
            ceiling=self.ceiling,
            batch_size=self.batch_size,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_access_request_digest(code: str, label: str) -> BatchedAccessRequestDigest:
    """Starts a batched access request digest in status idle."""
    return BatchedAccessRequestDigest(
        code=code,
        label=label,
        schema_version=0,
        phone="",
        column="",
        updated_at=0,
        category="",
        ceiling=0.0,
        batch_size=0,
        country="",
        status=BatchedAccessRequestDigestStatus.IDLE,
    )


class BatchedAccessRequestDigestRule(Protocol):
    """A rule a batched access request digest must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAccessRequestDigest) -> list[str]: ...


@dataclass
class BatchedAccessRequestDigestAllowedCountryRule:
    allowed: list[str]

    def check(self, item: BatchedAccessRequestDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is expired"]
        return []


@dataclass
class BatchedAccessRequestDigestRequiredLabelRule:
    message: str

    def check(self, item: BatchedAccessRequestDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAccessRequestDigestRequiredCodeRule:
    message: str

    def check(self, item: BatchedAccessRequestDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAccessRequestDigestRequiredColumnRule:
    message: str

    def check(self, item: BatchedAccessRequestDigest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAccessRequestDigestLabelLengthRule:
    max_length: int

    def check(self, item: BatchedAccessRequestDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAccessRequestDigestValidator:
    """Runs every rule of a batched access request digest."""

    rules: list[BatchedAccessRequestDigestRule]

    def validate(self, item: BatchedAccessRequestDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedAccessRequestDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAccessRequestDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_access_request_digest_validator() -> BatchedAccessRequestDigestValidator:
    return BatchedAccessRequestDigestValidator(
        rules=[BatchedAccessRequestDigestAllowedCountryRule(allowed=["adaptive", "primary", "global"]), BatchedAccessRequestDigestRequiredLabelRule(message="batched access request digest needs an entry"), BatchedAccessRequestDigestRequiredCodeRule(message="batched access request digest needs this field"), BatchedAccessRequestDigestRequiredColumnRule(message="batched access request digest needs a value"), BatchedAccessRequestDigestLabelLengthRule(max_length=1000)],
    )


class BatchedAccessRequestDigestStep(Protocol):
    """One step of the batched access request digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAccessRequestDigest, value: float) -> float: ...


@dataclass
class PercentBatchedAccessRequestDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedAccessRequestDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedAccessRequestDigestSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: BatchedAccessRequestDigest, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumBatchedAccessRequestDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedAccessRequestDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedAccessRequestDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedAccessRequestDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedAccessRequestDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedAccessRequestDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedAccessRequestDigestEngine:
    """Runs the batched access request digest steps in order and keeps a trace of each."""

    steps: list[BatchedAccessRequestDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedAccessRequestDigest) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedAccessRequestDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_access_request_digest_engine() -> BatchedAccessRequestDigestEngine:
    return BatchedAccessRequestDigestEngine(
        steps=[PercentBatchedAccessRequestDigestAdjuster(percent=-17.6), BatchedAccessRequestDigestSchemaVersionOffsetAdjuster(weight=0.76), MinimumBatchedAccessRequestDigestAdjuster(minimum=40.7), CapBatchedAccessRequestDigestAdjuster(cap=12089.0), RoundingBatchedAccessRequestDigestAdjuster(step=1.0)],
        trace=[],
        floor=2.6,
        ceiling=7259.3,
    )


def probe_batched_access_request_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-access-request-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_access_request_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_access_request_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39075.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39075.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_access_request_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
