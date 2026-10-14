"""Primary steward targets: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class PrimaryStewardTargetStatus(StrEnum):
    """Where a primary steward target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryStewardTarget:
    """A primary steward target as the steward team keeps it."""

    code: str
    label: str
    source: str
    dataset_id: str
    pinned: bool
    quantity: int
    status: PrimaryStewardTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryStewardTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryStewardTargetStatus) -> bool:
        match self.status:
            case PrimaryStewardTargetStatus.PLANNED:
                return next_ == PrimaryStewardTargetStatus.SCHEDULED
            case PrimaryStewardTargetStatus.SCHEDULED:
                return next_ == PrimaryStewardTargetStatus.COMPLETED
            case PrimaryStewardTargetStatus.IN_PROGRESS:
                match next_:
                    case PrimaryStewardTargetStatus.COMPLETED | PrimaryStewardTargetStatus.CANCELLED:
                        return True
                return False
            case PrimaryStewardTargetStatus.COMPLETED:
                match next_:
                    case PrimaryStewardTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryStewardTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary steward target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary steward target'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> PrimaryStewardTarget:
        return PrimaryStewardTarget(
            code=self.code,
            label=self.label,
            source=self.source,
            dataset_id=self.dataset_id,
            pinned=self.pinned,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_steward_target(code: str, label: str) -> PrimaryStewardTarget:
    """Starts a primary steward target in status planned."""
    return PrimaryStewardTarget(
        code=code,
        label=label,
        source="",
        dataset_id="",
        pinned=False,
        quantity=0,
        status=PrimaryStewardTargetStatus.PLANNED,
    )


class PrimaryStewardTargetRule(Protocol):
    """A rule a primary steward target must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryStewardTarget) -> list[str]: ...


@dataclass
class PrimaryStewardTargetAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: PrimaryStewardTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is above maximum"]
        return []


@dataclass
class PrimaryStewardTargetPinnedGuardRule:
    limit: int

    def check(self, item: PrimaryStewardTarget) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PrimaryStewardTargetLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryStewardTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStewardTargetCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryStewardTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryStewardTargetValidator:
    """Runs every rule of a primary steward target."""

    rules: list[PrimaryStewardTargetRule]

    def validate(self, item: PrimaryStewardTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryStewardTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryStewardTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_steward_target_validator() -> PrimaryStewardTargetValidator:
    return PrimaryStewardTargetValidator(
        rules=[PrimaryStewardTargetAllowedDatasetIdRule(allowed=["manual"]), PrimaryStewardTargetPinnedGuardRule(limit=1000), PrimaryStewardTargetLabelLengthRule(max_length=80), PrimaryStewardTargetCodePrefixRule(prefix="Q")],
    )


def primary_steward_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def primary_steward_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_steward_target(score: float) -> str:
    """Names the band a primary steward target score falls in."""
    if score < 4.6:
        return "minimal"
    if score < 25.0:
        return "low"
    if score < 54.8:
        return "watch"
    if score < 75.3:
        return "critical"
    return "high"


def merge_primary_steward_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
