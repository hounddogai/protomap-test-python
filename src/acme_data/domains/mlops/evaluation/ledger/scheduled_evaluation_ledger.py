"""Scheduled evaluation ledgers: the record, its policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledEvaluationLedgerStatus(StrEnum):
    """Where a scheduled evaluation ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledEvaluationLedger:
    """A scheduled evaluation ledger. Its code is unique within a tenant."""

    code: str
    title: str
    locale: str
    updated_at: int
    weight: float
    status: ScheduledEvaluationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationLedgerStatus) -> bool:
        match self.status:
            case ScheduledEvaluationLedgerStatus.CREATED:
                match next_:
                    case ScheduledEvaluationLedgerStatus.PUBLISHED:
                        return True
                return False
            case ScheduledEvaluationLedgerStatus.VALIDATED:
                match next_:
                    case ScheduledEvaluationLedgerStatus.PUBLISHED:
                        return True
                return False
            case ScheduledEvaluationLedgerStatus.PUBLISHED:
                match next_:
                    case ScheduledEvaluationLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledEvaluationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled evaluation ledger'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.updated_at) - self.weight, 2)

    def copy(self) -> ScheduledEvaluationLedger:
        return ScheduledEvaluationLedger(
            code=self.code,
            title=self.title,
            locale=self.locale,
            updated_at=self.updated_at,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_evaluation_ledger(code: str, title: str) -> ScheduledEvaluationLedger:
    """Starts a scheduled evaluation ledger in status created."""
    return ScheduledEvaluationLedger(
        code=code,
        title=title,
        locale="",
        updated_at=0,
        weight=0.0,
        status=ScheduledEvaluationLedgerStatus.CREATED,
    )


def scheduled_evaluation_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_evaluation_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_evaluation_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
