"""Tag policy batches: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.review.certification_review import certification_review_weight
from acme_data.domains.catalogops.certification.review.certification_slot import CertificationSlot
from acme_data.domains.catalogops.tag_policy.mapping.tag_policy_profile import (
    TagPolicyProfile,
    tag_policy_profile_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TagPolicyBatchStatus(StrEnum):
    """Where a tag policy batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TagPolicyBatch:
    """The record of a tag policy batch and its current status."""

    code: str
    name: str
    job_id: str
    dataset_id: str
    cost: float
    status: TagPolicyBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyBatchStatus) -> bool:
        match self.status:
            case TagPolicyBatchStatus.DRAFT:
                match next_:
                    case TagPolicyBatchStatus.PENDING | TagPolicyBatchStatus.ACTIVE:
                        return True
                return False
            case TagPolicyBatchStatus.PENDING:
                match next_:
                    case TagPolicyBatchStatus.CLOSED:
                        return True
                return False
            case TagPolicyBatchStatus.ACTIVE:
                return next_ == TagPolicyBatchStatus.CLOSED
            case TagPolicyBatchStatus.SUSPENDED:
                match next_:
                    case TagPolicyBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> TagPolicyBatch:
        return TagPolicyBatch(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            dataset_id=self.dataset_id,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tag_policy_batch(code: str, name: str) -> TagPolicyBatch:
    """Starts a tag policy batch in status draft."""
    return TagPolicyBatch(
        code=code,
        name=name,
        job_id="",
        dataset_id="",
        cost=0.0,
        status=TagPolicyBatchStatus.DRAFT,
    )


class TagPolicyBatchRule(Protocol):
    """A rule a tag policy batch must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyBatch) -> list[str]: ...


@dataclass
class TagPolicyBatchAllowedNameRule:
    allowed: list[str]

    def check(self, item: TagPolicyBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class TagPolicyBatchCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyBatchDatasetIdLengthRule:
    max_length: int

    def check(self, item: TagPolicyBatch) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyBatchCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyBatchValidator:
    """Runs every rule of a tag policy batch."""

    rules: list[TagPolicyBatchRule]

    def validate(self, item: TagPolicyBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_batch_validator() -> TagPolicyBatchValidator:
    return TagPolicyBatchValidator(
        rules=[TagPolicyBatchAllowedNameRule(allowed=[]), TagPolicyBatchCodeLengthRule(max_length=255), TagPolicyBatchDatasetIdLengthRule(max_length=120), TagPolicyBatchCodePrefixRule(prefix="X")],
    )


class TagPolicyBatchAdjuster(Protocol):
    """One step of the tag policy batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyBatch, value: float) -> float: ...


@dataclass
class NameTagPolicyBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TagPolicyBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTagPolicyBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTagPolicyBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyBatchEngine:
    """Runs the tag policy batch steps in order and keeps a trace of each."""

    steps: list[TagPolicyBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TagPolicyBatch) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[TagPolicyBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tag_policy_batch_engine() -> TagPolicyBatchEngine:
    return TagPolicyBatchEngine(
        steps=[NameTagPolicyBatchAdjuster(factors={"online": 0.91, "south": 1.37, "retail": 1.31}), MinimumTagPolicyBatchAdjuster(minimum=21.7), PercentTagPolicyBatchAdjuster(percent=24.9)],
        trace=[],
        floor=2.3,
        ceiling=87009.0,
    )


def normalize_tag_policy_batch_code(code: str) -> str:
    """Puts a tag policy batch code in its canonical TPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPB-"):
        return clean
    return f"TPB-{clean.replace(' ', '-')}"


def probe_tag_policy_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tag_policy_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_tag_policy_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_certification_slots_for_batch(items: list[CertificationSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_tag_policy_batches_from_slot(items: list[CertificationSlot]) -> list[TagPolicyBatch]:
    out: list[TagPolicyBatch] = []
    for item in items:
        derived = new_tag_policy_batch(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_tag_policy_batch(item: TagPolicyBatch) -> float:
    return certification_review_weight(5, True)


def summarize_tag_policy_profiles_for_batch(items: list[TagPolicyProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_tag_policy_batches_from_profile(items: list[TagPolicyProfile]) -> list[TagPolicyBatch]:
    out: list[TagPolicyBatch] = []
    for item in items:
        derived = new_tag_policy_batch(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_tag_policy_batch(item: TagPolicyBatch) -> str:
    return tag_policy_profile_bucket(item.measured_value())
