"""Purpose summaries: the record, its policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PurposeSummaryStatus(StrEnum):
    """Where a purpose summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PurposeSummary:
    """A purpose summary as the purpose team keeps it."""

    code: str
    title: str
    checksum: str
    notes: str
    unit: str
    capacity: int
    status: PurposeSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PurposeSummaryStatus) -> bool:
        match self.status:
            case PurposeSummaryStatus.IDLE:
                match next_:
                    case PurposeSummaryStatus.WARMING:
                        return True
                return False
            case PurposeSummaryStatus.WARMING:
                match next_:
                    case PurposeSummaryStatus.READY | PurposeSummaryStatus.STOPPED:
                        return True
                return False
            case PurposeSummaryStatus.READY:
                match next_:
                    case PurposeSummaryStatus.DRAINING:
                        return True
                return False
            case PurposeSummaryStatus.DRAINING:
                match next_:
                    case PurposeSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'purpose summary'} {self.code}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> PurposeSummary:
        return PurposeSummary(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            notes=self.notes,
            unit=self.unit,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_purpose_summary(code: str, title: str) -> PurposeSummary:
    """Starts a purpose summary in status idle."""
    return PurposeSummary(
        code=code,
        title=title,
        checksum="",
        notes="",
        unit="",
        capacity=0,
        status=PurposeSummaryStatus.IDLE,
    )


def purpose_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5938.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5938.0:
            break
        spent += amount
        accepted += 1
    return accepted


def purpose_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_purpose_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
