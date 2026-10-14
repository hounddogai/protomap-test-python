"""Batched idle cluster batches: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedIdleClusterBatchStatus(StrEnum):
    """Where a batched idle cluster batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedIdleClusterBatch:
    """The record of a batched idle cluster batch and its current status."""

    code: str
    label: str
    capacity: int
    currency: str
    minimum: float
    status: BatchedIdleClusterBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedIdleClusterBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedIdleClusterBatchStatus) -> bool:
        match self.status:
            case BatchedIdleClusterBatchStatus.CREATED:
                match next_:
                    case BatchedIdleClusterBatchStatus.RETIRED:
                        return True
                return False
            case BatchedIdleClusterBatchStatus.VALIDATED:
                match next_:
                    case BatchedIdleClusterBatchStatus.PUBLISHED | BatchedIdleClusterBatchStatus.RETIRED:
                        return True
                return False
            case BatchedIdleClusterBatchStatus.PUBLISHED:
                match next_:
                    case BatchedIdleClusterBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedIdleClusterBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched idle cluster batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.minimum + float(self.capacity), 2)

    def copy(self) -> BatchedIdleClusterBatch:
        return BatchedIdleClusterBatch(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            currency=self.currency,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_idle_cluster_batch(code: str, label: str) -> BatchedIdleClusterBatch:
    """Starts a batched idle cluster batch in status created."""
    return BatchedIdleClusterBatch(
        code=code,
        label=label,
        capacity=0,
        currency="",
        minimum=0.0,
        status=BatchedIdleClusterBatchStatus.CREATED,
    )


class BatchedIdleClusterBatchRule(Protocol):
    """A rule a batched idle cluster batch must pass. Check returns its problems, or none."""

    def check(self, item: BatchedIdleClusterBatch) -> list[str]: ...


@dataclass
class BatchedIdleClusterBatchRequiredCodeRule:
    message: str

    def check(self, item: BatchedIdleClusterBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedIdleClusterBatchRequiredCurrencyRule:
    message: str

    def check(self, item: BatchedIdleClusterBatch) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedIdleClusterBatchCodePrefixRule:
    prefix: str

    def check(self, item: BatchedIdleClusterBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedIdleClusterBatchCurrencyLengthRule:
    max_length: int

    def check(self, item: BatchedIdleClusterBatch) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIdleClusterBatchValidator:
    """Runs every rule of a batched idle cluster batch."""

    rules: list[BatchedIdleClusterBatchRule]

    def validate(self, item: BatchedIdleClusterBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedIdleClusterBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedIdleClusterBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_idle_cluster_batch_validator() -> BatchedIdleClusterBatchValidator:
    return BatchedIdleClusterBatchValidator(
        rules=[BatchedIdleClusterBatchRequiredCodeRule(message="batched idle cluster batch needs a value"), BatchedIdleClusterBatchRequiredCurrencyRule(message="batched idle cluster batch needs a value"), BatchedIdleClusterBatchCodePrefixRule(prefix="OPS"), BatchedIdleClusterBatchCurrencyLengthRule(max_length=16)],
    )


def batched_idle_cluster_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_batched_idle_cluster_batch_code(code: str) -> str:
    """Puts a batched idle cluster batch code in its canonical BICB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BICB-"):
        return clean
    return f"BICB-{clean.replace(' ', '-')}"


def merge_batched_idle_cluster_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_idle_cluster_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84595.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84595.0:
            break
        spent += amount
        accepted += 1
    return accepted
