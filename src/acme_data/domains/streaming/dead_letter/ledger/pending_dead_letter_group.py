"""Pending dead letter groups: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.regional_schema_agreement.global_schema_baseline import GlobalSchemaBaseline
from acme_data.domains.streaming.schema.regional_schema_agreement.manual_schema_agreement import (
    normalize_manual_schema_agreement_code,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingDeadLetterGroupStatus(StrEnum):
    """Where a pending dead letter group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingDeadLetterGroup:
    """A pending dead letter group as the dead letter team keeps it."""

    code: str
    title: str
    pinned: bool
    bytes_scanned: int
    freshness_hours: int
    status: PendingDeadLetterGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeadLetterGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingDeadLetterGroupStatus) -> bool:
        match self.status:
            case PendingDeadLetterGroupStatus.REQUESTED:
                match next_:
                    case PendingDeadLetterGroupStatus.GRANTED | PendingDeadLetterGroupStatus.REVOKED:
                        return True
                return False
            case PendingDeadLetterGroupStatus.GRANTED:
                match next_:
                    case PendingDeadLetterGroupStatus.EXPIRED:
                        return True
                return False
            case PendingDeadLetterGroupStatus.REVOKED:
                match next_:
                    case PendingDeadLetterGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDeadLetterGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dead letter group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.bytes_scanned), 2)

    def copy(self) -> PendingDeadLetterGroup:
        return PendingDeadLetterGroup(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            bytes_scanned=self.bytes_scanned,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_dead_letter_group(code: str, title: str) -> PendingDeadLetterGroup:
    """Starts a pending dead letter group in status requested."""
    return PendingDeadLetterGroup(
        code=code,
        title=title,
        pinned=False,
        bytes_scanned=0,
        freshness_hours=0,
        status=PendingDeadLetterGroupStatus.REQUESTED,
    )


class PendingDeadLetterGroupRule(Protocol):
    """A rule a pending dead letter group must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeadLetterGroup) -> list[str]: ...


@dataclass
class PendingDeadLetterGroupCodeLengthRule:
    max_length: int

    def check(self, item: PendingDeadLetterGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeadLetterGroupRequiredTitleRule:
    message: str

    def check(self, item: PendingDeadLetterGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterGroupPinnedGuardRule:
    limit: int

    def check(self, item: PendingDeadLetterGroup) -> list[str]:
        if item.pinned and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PendingDeadLetterGroupFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PendingDeadLetterGroup) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingDeadLetterGroupValidator:
    """Runs every rule of a pending dead letter group."""

    rules: list[PendingDeadLetterGroupRule]

    def validate(self, item: PendingDeadLetterGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDeadLetterGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeadLetterGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_dead_letter_group_validator() -> PendingDeadLetterGroupValidator:
    return PendingDeadLetterGroupValidator(
        rules=[PendingDeadLetterGroupCodeLengthRule(max_length=3600), PendingDeadLetterGroupRequiredTitleRule(message="pending dead letter group needs an entry"), PendingDeadLetterGroupPinnedGuardRule(limit=3600), PendingDeadLetterGroupFreshnessHoursRangeRule(min=32, max=32)],
    )


def pending_dead_letter_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_pending_dead_letter_group(score: float) -> str:
    """Names the band a pending dead letter group score falls in."""
    if score < 1.5:
        return "ok"
    if score < 96.1:
        return "critical"
    return "medium"


def normalize_pending_dead_letter_group_code(code: str) -> str:
    """Puts a pending dead letter group code in its canonical PDLG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDLG-"):
        return clean
    return f"PDLG-{clean.replace(' ', '-')}"


def pending_dead_letter_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75767.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75767.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_schema_baselines_for_group(items: list[GlobalSchemaBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_pending_dead_letter_groups_from_baseline(
    items: list[GlobalSchemaBaseline],
) -> list[PendingDeadLetterGroup]:
    out: list[PendingDeadLetterGroup] = []
    for item in items:
        derived = new_pending_dead_letter_group(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_pending_dead_letter_group(item: PendingDeadLetterGroup) -> str:
    return normalize_manual_schema_agreement_code(item.code)
