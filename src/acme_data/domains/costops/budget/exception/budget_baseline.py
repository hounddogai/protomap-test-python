"""Budget baselines: the record, its policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BudgetBaselineStatus(StrEnum):
    """Where a budget baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BudgetBaseline:
    """One budget baseline, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    tags: list[str]
    revision: int
    partition: str
    status: BudgetBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BudgetBaselineStatus) -> bool:
        match self.status:
            case BudgetBaselineStatus.DRAFT:
                match next_:
                    case BudgetBaselineStatus.PENDING | BudgetBaselineStatus.CLOSED:
                        return True
                return False
            case BudgetBaselineStatus.PENDING:
                return next_ == BudgetBaselineStatus.SUSPENDED
            case BudgetBaselineStatus.ACTIVE:
                return next_ == BudgetBaselineStatus.SUSPENDED or next_ == BudgetBaselineStatus.CLOSED
            case BudgetBaselineStatus.SUSPENDED:
                return next_ == BudgetBaselineStatus.CLOSED
        return False

    def move_to(self, next_: BudgetBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'budget baseline'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.revision) * self.drift, 2)

    def copy(self) -> BudgetBaseline:
        return BudgetBaseline(
            code=self.code,
            title=self.title,
            drift=self.drift,
            tags=self.tags,
            revision=self.revision,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_budget_baseline(code: str, title: str) -> BudgetBaseline:
    """Starts a budget baseline in status draft."""
    return BudgetBaseline(
        code=code,
        title=title,
        drift=0.0,
        tags=[],
        revision=0,
        partition="",
        status=BudgetBaselineStatus.DRAFT,
    )


def merge_budget_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_budget_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
