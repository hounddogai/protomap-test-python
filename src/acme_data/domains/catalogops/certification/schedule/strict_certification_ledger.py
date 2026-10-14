"""Strict certification ledgers: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StrictCertificationLedgerStatus(StrEnum):
    """Where a strict certification ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictCertificationLedger:
    """A strict certification ledger as the certification team keeps it."""

    code: str
    label: str
    rate: float
    updated_at: int
    minimum: float
    description: str
    null_ratio: float
    retries: int
    status: StrictCertificationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCertificationLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictCertificationLedgerStatus) -> bool:
        match self.status:
            case StrictCertificationLedgerStatus.CREATED:
                match next_:
                    case StrictCertificationLedgerStatus.VALIDATED | StrictCertificationLedgerStatus.PUBLISHED:
                        return True
                return False
            case StrictCertificationLedgerStatus.VALIDATED:
                return next_ == StrictCertificationLedgerStatus.PUBLISHED or next_ == StrictCertificationLedgerStatus.RETIRED
            case StrictCertificationLedgerStatus.PUBLISHED:
                match next_:
                    case StrictCertificationLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCertificationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict certification ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.retries) + float(self.updated_at), 2)

    def copy(self) -> StrictCertificationLedger:
        return StrictCertificationLedger(
            code=self.code,
            label=self.label,
            rate=self.rate,
            updated_at=self.updated_at,
            minimum=self.minimum,
            description=self.description,
            null_ratio=self.null_ratio,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_certification_ledger(code: str, label: str) -> StrictCertificationLedger:
    """Starts a strict certification ledger in status created."""
    return StrictCertificationLedger(
        code=code,
        label=label,
        rate=0.0,
        updated_at=0,
        minimum=0.0,
        description="",
        null_ratio=0.0,
        retries=0,
        status=StrictCertificationLedgerStatus.CREATED,
    )


class StrictCertificationLedgerRule(Protocol):
    """A rule a strict certification ledger must pass. Check returns its problems, or none."""

    def check(self, item: StrictCertificationLedger) -> list[str]: ...


@dataclass
class StrictCertificationLedgerLabelLengthRule:
    max_length: int

    def check(self, item: StrictCertificationLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCertificationLedgerMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StrictCertificationLedger) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class StrictCertificationLedgerCodeLengthRule:
    max_length: int

    def check(self, item: StrictCertificationLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCertificationLedgerValidator:
    """Runs every rule of a strict certification ledger."""

    rules: list[StrictCertificationLedgerRule]

    def validate(self, item: StrictCertificationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCertificationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCertificationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_certification_ledger_validator() -> StrictCertificationLedgerValidator:
    return StrictCertificationLedgerValidator(
        rules=[StrictCertificationLedgerLabelLengthRule(max_length=16), StrictCertificationLedgerMinimumRangeRule(min=10.0, max=4484.6), StrictCertificationLedgerCodeLengthRule(max_length=16)],
    )


def classify_strict_certification_ledger(score: float) -> str:
    """Names the band a strict certification ledger score falls in."""
    if score < 25.0:
        return "critical"
    if score < 58.9:
        return "watch"
    if score < 62.5:
        return "high"
    if score < 78.8:
        return "medium"
    return "ok"


def strict_certification_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
