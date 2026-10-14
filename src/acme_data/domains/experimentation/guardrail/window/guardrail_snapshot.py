"""Guardrail snapshots: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.item.global_metric_target import classify_global_metric_target
from acme_data.domains.experimentation.metric.item.metric_batch import MetricBatch
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class GuardrailSnapshotStatus(StrEnum):
    """Where a guardrail snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GuardrailSnapshot:
    """The record of a guardrail snapshot and its current status."""

    code: str
    label: str
    margin: float
    checksum: str
    source: str
    quantity: int
    external_ref: str
    sample_rate: float
    version: int
    status: GuardrailSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GuardrailSnapshotStatus) -> bool:
        match self.status:
            case GuardrailSnapshotStatus.PROPOSED:
                return next_ == GuardrailSnapshotStatus.REJECTED or next_ == GuardrailSnapshotStatus.WITHDRAWN
            case GuardrailSnapshotStatus.APPROVED:
                match next_:
                    case GuardrailSnapshotStatus.WITHDRAWN:
                        return True
                return False
            case GuardrailSnapshotStatus.REJECTED:
                match next_:
                    case GuardrailSnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'guardrail snapshot'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.version) - float(self.quantity), 2)

    def copy(self) -> GuardrailSnapshot:
        return GuardrailSnapshot(
            code=self.code,
            label=self.label,
            margin=self.margin,
            checksum=self.checksum,
            source=self.source,
            quantity=self.quantity,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_guardrail_snapshot(code: str, label: str) -> GuardrailSnapshot:
    """Starts a guardrail snapshot in status proposed."""
    return GuardrailSnapshot(
        code=code,
        label=label,
        margin=0.0,
        checksum="",
        source="",
        quantity=0,
        external_ref="",
        sample_rate=0.0,
        version=0,
        status=GuardrailSnapshotStatus.PROPOSED,
    )


class GuardrailSnapshotRule(Protocol):
    """A rule a guardrail snapshot must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailSnapshot) -> list[str]: ...


@dataclass
class GuardrailSnapshotSourceLengthRule:
    max_length: int

    def check(self, item: GuardrailSnapshot) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailSnapshotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailSnapshot) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class GuardrailSnapshotRequiredChecksumRule:
    message: str

    def check(self, item: GuardrailSnapshot) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailSnapshotSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailSnapshot) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class GuardrailSnapshotAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: GuardrailSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is missing"]
        return []


@dataclass
class GuardrailSnapshotMarginRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailSnapshot) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class GuardrailSnapshotValidator:
    """Runs every rule of a guardrail snapshot."""

    rules: list[GuardrailSnapshotRule]

    def validate(self, item: GuardrailSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_snapshot_validator() -> GuardrailSnapshotValidator:
    return GuardrailSnapshotValidator(
        rules=[GuardrailSnapshotSourceLengthRule(max_length=80), GuardrailSnapshotQuantityRangeRule(min=32, max=255), GuardrailSnapshotRequiredChecksumRule(message="guardrail snapshot needs this field"), GuardrailSnapshotSampleRateRangeRule(min=4.1, max=3906.5), GuardrailSnapshotAllowedExternalRefRule(allowed=["primary", "manual"]), GuardrailSnapshotMarginRangeRule(min=1.0, max=3250.8)],
    )


def guardrail_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47760.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47760.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_guardrail_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_guardrail_snapshot(score: float) -> str:
    """Names the band a guardrail snapshot score falls in."""
    if score < 4.7:
        return "medium"
    if score < 96.7:
        return "elevated"
    return "critical"


def summarize_metric_batches_for_snapshot(items: list[MetricBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_guardrail_snapshots_from_batch(items: list[MetricBatch]) -> list[GuardrailSnapshot]:
    out: list[GuardrailSnapshot] = []
    for item in items:
        derived = new_guardrail_snapshot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_guardrail_snapshot(item: GuardrailSnapshot) -> str:
    return classify_global_metric_target(item.adjusted_total())
