"""Batched chargeback adjustments: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedChargebackAdjustmentStatus(StrEnum):
    """Where a batched chargeback adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedChargebackAdjustment:
    """A batched chargeback adjustment. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    duration_minutes: int
    job_id: str
    contact_email: str
    freshness_hours: int
    amount: float
    capacity: int
    minimum: float
    status: BatchedChargebackAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedChargebackAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedChargebackAdjustmentStatus) -> bool:
        match self.status:
            case BatchedChargebackAdjustmentStatus.PROPOSED:
                match next_:
                    case BatchedChargebackAdjustmentStatus.WITHDRAWN:
                        return True
                return False
            case BatchedChargebackAdjustmentStatus.APPROVED:
                return next_ == BatchedChargebackAdjustmentStatus.REJECTED or next_ == BatchedChargebackAdjustmentStatus.WITHDRAWN
            case BatchedChargebackAdjustmentStatus.REJECTED:
                match next_:
                    case BatchedChargebackAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedChargebackAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched chargeback adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.capacity) - self.minimum, 2)

    def copy(self) -> BatchedChargebackAdjustment:
        return BatchedChargebackAdjustment(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            duration_minutes=self.duration_minutes,
            job_id=self.job_id,
            contact_email=self.contact_email,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            capacity=self.capacity,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_chargeback_adjustment(code: str, label: str) -> BatchedChargebackAdjustment:
    """Starts a batched chargeback adjustment in status proposed."""
    return BatchedChargebackAdjustment(
        code=code,
        label=label,
        starts_at=0,
        duration_minutes=0,
        job_id="",
        contact_email="",
        freshness_hours=0,
        amount=0.0,
        capacity=0,
        minimum=0.0,
        status=BatchedChargebackAdjustmentStatus.PROPOSED,
    )


class BatchedChargebackAdjustmentRule(Protocol):
    """A rule a batched chargeback adjustment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedChargebackAdjustment) -> list[str]: ...


@dataclass
class BatchedChargebackAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: BatchedChargebackAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedChargebackAdjustmentJobIdLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackAdjustment) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackAdjustmentLabelLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackAdjustment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackAdjustmentContactEmailLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackAdjustment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackAdjustmentRequiredJobIdRule:
    message: str

    def check(self, item: BatchedChargebackAdjustment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedChargebackAdjustmentValidator:
    """Runs every rule of a batched chargeback adjustment."""

    rules: list[BatchedChargebackAdjustmentRule]

    def validate(self, item: BatchedChargebackAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedChargebackAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedChargebackAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_chargeback_adjustment_validator() -> BatchedChargebackAdjustmentValidator:
    return BatchedChargebackAdjustmentValidator(
        rules=[BatchedChargebackAdjustmentRequiredCodeRule(message="batched chargeback adjustment needs a value"), BatchedChargebackAdjustmentJobIdLengthRule(max_length=86400), BatchedChargebackAdjustmentLabelLengthRule(max_length=3600), BatchedChargebackAdjustmentContactEmailLengthRule(max_length=255), BatchedChargebackAdjustmentCodeLengthRule(max_length=120), BatchedChargebackAdjustmentRequiredJobIdRule(message="batched chargeback adjustment needs an entry")],
    )


def batched_chargeback_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_batched_chargeback_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-chargeback-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_chargeback_adjustment_code(code: str) -> str:
    """Puts a batched chargeback adjustment code in its canonical BCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCA-"):
        return clean
    return f"BCA-{clean.replace(' ', '-')}"
