"""Pending chargeback digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingChargebackDigestStatus(StrEnum):
    """Where a pending chargeback digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingChargebackDigest:
    """A pending chargeback digest as the chargeback team keeps it."""

    code: str
    label: str
    sample_rate: float
    maximum: float
    archived: bool
    weight: float
    channel: str
    updated_at: int
    status: PendingChargebackDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingChargebackDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingChargebackDigestStatus) -> bool:
        match self.status:
            case PendingChargebackDigestStatus.IDLE:
                match next_:
                    case PendingChargebackDigestStatus.READY | PendingChargebackDigestStatus.STOPPED:
                        return True
                return False
            case PendingChargebackDigestStatus.WARMING:
                match next_:
                    case PendingChargebackDigestStatus.READY | PendingChargebackDigestStatus.STOPPED:
                        return True
                return False
            case PendingChargebackDigestStatus.READY:
                match next_:
                    case PendingChargebackDigestStatus.STOPPED:
                        return True
                return False
            case PendingChargebackDigestStatus.DRAINING:
                return next_ == PendingChargebackDigestStatus.STOPPED
        return False

    def move_to(self, next_: PendingChargebackDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending chargeback digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(self.maximum + self.sample_rate, 2)

    def copy(self) -> PendingChargebackDigest:
        return PendingChargebackDigest(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            archived=self.archived,
            weight=self.weight,
            channel=self.channel,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_chargeback_digest(code: str, label: str) -> PendingChargebackDigest:
    """Starts a pending chargeback digest in status idle."""
    return PendingChargebackDigest(
        code=code,
        label=label,
        sample_rate=0.0,
        maximum=0.0,
        archived=False,
        weight=0.0,
        channel="",
        updated_at=0,
        status=PendingChargebackDigestStatus.IDLE,
    )


class PendingChargebackDigestRule(Protocol):
    """A rule a pending chargeback digest must pass. Check returns its problems, or none."""

    def check(self, item: PendingChargebackDigest) -> list[str]: ...


@dataclass
class PendingChargebackDigestCodePrefixRule:
    prefix: str

    def check(self, item: PendingChargebackDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingChargebackDigestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PendingChargebackDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class PendingChargebackDigestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingChargebackDigest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingChargebackDigestWeightRangeRule:
    min: float
    max: float

    def check(self, item: PendingChargebackDigest) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingChargebackDigestCodeLengthRule:
    max_length: int

    def check(self, item: PendingChargebackDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingChargebackDigestValidator:
    """Runs every rule of a pending chargeback digest."""

    rules: list[PendingChargebackDigestRule]

    def validate(self, item: PendingChargebackDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingChargebackDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingChargebackDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_chargeback_digest_validator() -> PendingChargebackDigestValidator:
    return PendingChargebackDigestValidator(
        rules=[PendingChargebackDigestCodePrefixRule(prefix="Q"), PendingChargebackDigestAllowedLabelRule(allowed=["capped", "rolling", "scheduled"]), PendingChargebackDigestSampleRateRangeRule(min=9.8, max=4386.1), PendingChargebackDigestWeightRangeRule(min=1.9, max=813.7), PendingChargebackDigestCodeLengthRule(max_length=120)],
    )


class PendingChargebackDigestFactor(Protocol):
    """One step of the pending chargeback digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingChargebackDigest, value: float) -> float: ...


@dataclass
class FlaggedPendingChargebackDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingChargebackDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingChargebackDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingChargebackDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPendingChargebackDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingChargebackDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingChargebackDigestSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: PendingChargebackDigest, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapPendingChargebackDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingChargebackDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingChargebackDigestEngine:
    """Runs the pending chargeback digest steps in order and keeps a trace of each."""

    steps: list[PendingChargebackDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingChargebackDigest) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[PendingChargebackDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_chargeback_digest_engine(flags: Registry) -> PendingChargebackDigestEngine:
    return PendingChargebackDigestEngine(
        steps=[FlaggedPendingChargebackDigestAdjuster(flags=flags, flag="pending-chargeback-digest-weighted", percent=-6.8), MinimumPendingChargebackDigestAdjuster(minimum=8.3), RoundingPendingChargebackDigestAdjuster(step=0.25), PendingChargebackDigestSampleRateOffsetAdjuster(weight=1.55), CapPendingChargebackDigestAdjuster(cap=5617.0)],
        trace=[],
        floor=2.2,
        ceiling=22522.0,
    )


def pending_chargeback_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_pending_chargeback_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_chargeback_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56040.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56040.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_pending_chargeback_digest(score: float) -> str:
    """Names the band a pending chargeback digest score falls in."""
    if score < 5.4:
        return "minimal"
    if score < 12.6:
        return "elevated"
    if score < 23.6:
        return "watch"
    return "low"
