"""Storage tier assignments: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.chargeback_baseline.fallback_chargeback_baseline import (
    normalize_fallback_chargeback_baseline_code,
)
from acme_data.domains.costops.chargeback.chargeback_baseline.fallback_chargeback_ledger import (
    FallbackChargebackLedger,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StorageTierAssignmentStatus(StrEnum):
    """Where a storage tier assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StorageTierAssignment:
    """The record of a storage tier assignment and its current status."""

    code: str
    name: str
    floor_value: float
    score: float
    watermark: int
    checksum: str
    column: str
    threshold: float
    currency: str
    status: StorageTierAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierAssignmentStatus) -> bool:
        match self.status:
            case StorageTierAssignmentStatus.REQUESTED:
                match next_:
                    case StorageTierAssignmentStatus.GRANTED | StorageTierAssignmentStatus.REVOKED:
                        return True
                return False
            case StorageTierAssignmentStatus.GRANTED:
                match next_:
                    case StorageTierAssignmentStatus.REVOKED | StorageTierAssignmentStatus.EXPIRED:
                        return True
                return False
            case StorageTierAssignmentStatus.REVOKED:
                match next_:
                    case StorageTierAssignmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_total(self) -> float:
        return round(self.threshold + self.floor_value, 2)

    def copy(self) -> StorageTierAssignment:
        return StorageTierAssignment(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            score=self.score,
            watermark=self.watermark,
            checksum=self.checksum,
            column=self.column,
            threshold=self.threshold,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_assignment(code: str, name: str) -> StorageTierAssignment:
    """Starts a storage tier assignment in status requested."""
    return StorageTierAssignment(
        code=code,
        name=name,
        floor_value=0.0,
        score=0.0,
        watermark=0,
        checksum="",
        column="",
        threshold=0.0,
        currency="",
        status=StorageTierAssignmentStatus.REQUESTED,
    )


class StorageTierAssignmentRule(Protocol):
    """A rule a storage tier assignment must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierAssignment) -> list[str]: ...


@dataclass
class StorageTierAssignmentRequiredColumnRule:
    message: str

    def check(self, item: StorageTierAssignment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierAssignmentNameLengthRule:
    max_length: int

    def check(self, item: StorageTierAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAssignmentValidator:
    """Runs every rule of a storage tier assignment."""

    rules: list[StorageTierAssignmentRule]

    def validate(self, item: StorageTierAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_assignment_validator() -> StorageTierAssignmentValidator:
    return StorageTierAssignmentValidator(
        rules=[StorageTierAssignmentRequiredColumnRule(message="storage tier assignment needs a value"), StorageTierAssignmentNameLengthRule(max_length=1000), StorageTierAssignmentCodeLengthRule(max_length=16)],
    )


@dataclass
class StorageTierAssignmentView:
    """How screens and exports show a storage tier assignment."""

    code_text: str
    name: str
    floor_value: str
    score: str
    watermark_text: str
    checksum_text: str
    column_text: str
    threshold: str
    currency: str
    status_label: str


def to_storage_tier_assignment_view(item: StorageTierAssignment) -> StorageTierAssignmentView:
    return StorageTierAssignmentView(
        code_text=truncate(item.code, 120),
        name=item.name,
        floor_value=format(item.floor_value, ".2f"),
        score=format(item.score, ".2f"),
        watermark_text=str(item.watermark),
        checksum_text=item.checksum,
        column_text=item.column,
        threshold=format(item.threshold, ".2f"),
        currency=truncate(item.currency, 80),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_assignment_views(items: list[StorageTierAssignment]) -> list[StorageTierAssignmentView]:
    views: list[StorageTierAssignmentView] = []
    for item in items:
        views.append(to_storage_tier_assignment_view(item))
    return views


def sum_storage_tier_assignment_view(view: StorageTierAssignmentView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_score = float(view.score)
    parsed_watermark = int(view.watermark_text)
    return parsed_floor_value + parsed_score + float(parsed_watermark)


def merge_storage_tier_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def storage_tier_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_storage_tier_assignment(score: float) -> str:
    """Names the band a storage tier assignment score falls in."""
    if score < 8.3:
        return "ok"
    if score < 33.3:
        return "low"
    if score < 50.3:
        return "critical"
    return "minimal"


def summarize_fallback_chargeback_ledgers_for_assignment(items: list[FallbackChargebackLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_storage_tier_assignments_from_ledger(
    items: list[FallbackChargebackLedger],
) -> list[StorageTierAssignment]:
    out: list[StorageTierAssignment] = []
    for item in items:
        derived = new_storage_tier_assignment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_storage_tier_assignment(item: StorageTierAssignment) -> str:
    return normalize_fallback_chargeback_baseline_code(item.code)
