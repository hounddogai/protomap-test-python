"""Expectation targets: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.claim.expectation_claim import normalize_expectation_claim_code
from acme_data.domains.quality.expectation.claim.expectation_schedule import ExpectationSchedule
from acme_data.domains.quality.quarantine.audit.pending_quarantine_audit import (
    PendingQuarantineAudit,
    pending_quarantine_audit_weight,
)
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExpectationTargetStatus(StrEnum):
    """Where a expectation target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExpectationTarget:
    """A expectation target. Its code is unique within a tenant."""

    code: str
    title: str
    retries: int
    quantity: int
    checksum: str
    job_id: str
    duration_minutes: int
    null_ratio: float
    status: ExpectationTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExpectationTargetStatus) -> bool:
        match self.status:
            case ExpectationTargetStatus.PLANNED:
                return next_ == ExpectationTargetStatus.COMPLETED or next_ == ExpectationTargetStatus.CANCELLED
            case ExpectationTargetStatus.SCHEDULED:
                match next_:
                    case ExpectationTargetStatus.IN_PROGRESS:
                        return True
                return False
            case ExpectationTargetStatus.IN_PROGRESS:
                match next_:
                    case ExpectationTargetStatus.COMPLETED:
                        return True
                return False
            case ExpectationTargetStatus.COMPLETED:
                return next_ == ExpectationTargetStatus.CANCELLED
        return False

    def move_to(self, next_: ExpectationTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'expectation target'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.quantity) - float(self.duration_minutes), 2)

    def copy(self) -> ExpectationTarget:
        return ExpectationTarget(
            code=self.code,
            title=self.title,
            retries=self.retries,
            quantity=self.quantity,
            checksum=self.checksum,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_expectation_target(code: str, title: str) -> ExpectationTarget:
    """Starts a expectation target in status planned."""
    return ExpectationTarget(
        code=code,
        title=title,
        retries=0,
        quantity=0,
        checksum="",
        job_id="",
        duration_minutes=0,
        null_ratio=0.0,
        status=ExpectationTargetStatus.PLANNED,
    )


class ExpectationTargetRule(Protocol):
    """A rule a expectation target must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationTarget) -> list[str]: ...


@dataclass
class ExpectationTargetChecksumLengthRule:
    max_length: int

    def check(self, item: ExpectationTarget) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationTargetTitleLengthRule:
    max_length: int

    def check(self, item: ExpectationTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationTargetNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationTarget) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ExpectationTargetCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationTargetQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationTarget) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationTargetValidator:
    """Runs every rule of a expectation target."""

    rules: list[ExpectationTargetRule]

    def validate(self, item: ExpectationTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_target_validator() -> ExpectationTargetValidator:
    return ExpectationTargetValidator(
        rules=[ExpectationTargetChecksumLengthRule(max_length=32), ExpectationTargetTitleLengthRule(max_length=120), ExpectationTargetNullRatioRangeRule(min=8.6, max=4806.3), ExpectationTargetCodeLengthRule(max_length=1000), ExpectationTargetQuantityRangeRule(min=1000, max=86400)],
    )


class ExpectationTargetAdjuster(Protocol):
    """One step of the expectation target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationTarget, value: float) -> float: ...


@dataclass
class RoundingExpectationTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentExpectationTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExpectationTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExpectationTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExpectationTargetEngine:
    """Runs the expectation target steps in order and keeps a trace of each."""

    steps: list[ExpectationTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationTarget) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_target_engine() -> ExpectationTargetEngine:
    return ExpectationTargetEngine(
        steps=[RoundingExpectationTargetAdjuster(step=0.1), PercentExpectationTargetAdjuster(percent=-22.6), MinimumExpectationTargetAdjuster(minimum=47.2), TieredExpectationTargetAdjuster(bounds=[4355.0, 4727.0, 7709.0, 8296.0], rates=[1.0, 0.84, 0.98, 1.04])],
        trace=[],
        floor=0.9,
        ceiling=77940.7,
    )


def expectation_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_expectation_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_quarantine_audits_for_target(items: list[PendingQuarantineAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_expectation_targets_from_audit(items: list[PendingQuarantineAudit]) -> list[ExpectationTarget]:
    out: list[ExpectationTarget] = []
    for item in items:
        derived = new_expectation_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_expectation_target(item: ExpectationTarget) -> float:
    return pending_quarantine_audit_weight(9, True)


def summarize_expectation_schedules_for_target(items: list[ExpectationSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_expectation_targets_from_schedule(items: list[ExpectationSchedule]) -> list[ExpectationTarget]:
    out: list[ExpectationTarget] = []
    for item in items:
        derived = new_expectation_target(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_expectation_target(item: ExpectationTarget) -> str:
    return normalize_expectation_claim_code(item.code)
