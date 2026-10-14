"""Manual partition plan adjustments: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualPartitionPlanAdjustmentStatus(StrEnum):
    """Where a manual partition plan adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualPartitionPlanAdjustment:
    """One manual partition plan adjustment, with what the planners need to act on it."""

    code: str
    name: str
    notes: str
    tags: list[str]
    watermark: int
    grace_days: int
    floor_value: float
    status: ManualPartitionPlanAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPartitionPlanAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualPartitionPlanAdjustmentStatus) -> bool:
        match self.status:
            case ManualPartitionPlanAdjustmentStatus.PROPOSED:
                return next_ == ManualPartitionPlanAdjustmentStatus.REJECTED or next_ == ManualPartitionPlanAdjustmentStatus.WITHDRAWN
            case ManualPartitionPlanAdjustmentStatus.APPROVED:
                match next_:
                    case ManualPartitionPlanAdjustmentStatus.REJECTED:
                        return True
                return False
            case ManualPartitionPlanAdjustmentStatus.REJECTED:
                return next_ == ManualPartitionPlanAdjustmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualPartitionPlanAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual partition plan adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.watermark), 2)

    def copy(self) -> ManualPartitionPlanAdjustment:
        return ManualPartitionPlanAdjustment(
            code=self.code,
            name=self.name,
            notes=self.notes,
            tags=self.tags,
            watermark=self.watermark,
            grace_days=self.grace_days,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_partition_plan_adjustment(code: str, name: str) -> ManualPartitionPlanAdjustment:
    """Starts a manual partition plan adjustment in status proposed."""
    return ManualPartitionPlanAdjustment(
        code=code,
        name=name,
        notes="",
        tags=[],
        watermark=0,
        grace_days=0,
        floor_value=0.0,
        status=ManualPartitionPlanAdjustmentStatus.PROPOSED,
    )


class ManualPartitionPlanAdjustmentRule(Protocol):
    """A rule a manual partition plan adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ManualPartitionPlanAdjustment) -> list[str]: ...


@dataclass
class ManualPartitionPlanAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ManualPartitionPlanAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualPartitionPlanAdjustmentRequiredNotesRule:
    message: str

    def check(self, item: ManualPartitionPlanAdjustment) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualPartitionPlanAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualPartitionPlanAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ManualPartitionPlanAdjustmentValidator:
    """Runs every rule of a manual partition plan adjustment."""

    rules: list[ManualPartitionPlanAdjustmentRule]

    def validate(self, item: ManualPartitionPlanAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualPartitionPlanAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualPartitionPlanAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_partition_plan_adjustment_validator() -> ManualPartitionPlanAdjustmentValidator:
    return ManualPartitionPlanAdjustmentValidator(
        rules=[ManualPartitionPlanAdjustmentCodeLengthRule(max_length=64), ManualPartitionPlanAdjustmentRequiredNotesRule(message="manual partition plan adjustment needs a value"), ManualPartitionPlanAdjustmentAllowedCodeRule(allowed=[])],
    )


def manual_partition_plan_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_partition_plan_adjustment_code(code: str) -> str:
    """Puts a manual partition plan adjustment code in its canonical MPPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPPA-"):
        return clean
    return f"MPPA-{clean.replace(' ', '-')}"
