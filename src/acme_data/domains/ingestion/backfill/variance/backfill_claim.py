"""Backfill claims: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillClaimStatus(StrEnum):
    """Where a backfill claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BackfillClaim:
    """The record of a backfill claim and its current status."""

    code: str
    name: str
    null_ratio: float
    revision: int
    retries: int
    row_count: int
    score: float
    status: BackfillClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BackfillClaimStatus) -> bool:
        match self.status:
            case BackfillClaimStatus.PLANNED:
                return next_ == BackfillClaimStatus.CANCELLED
            case BackfillClaimStatus.SCHEDULED:
                return next_ == BackfillClaimStatus.COMPLETED
            case BackfillClaimStatus.IN_PROGRESS:
                return next_ == BackfillClaimStatus.COMPLETED or next_ == BackfillClaimStatus.CANCELLED
            case BackfillClaimStatus.COMPLETED:
                return next_ == BackfillClaimStatus.CANCELLED
        return False

    def move_to(self, next_: BackfillClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'backfill claim'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.revision) * float(self.row_count), 2)

    def copy(self) -> BackfillClaim:
        return BackfillClaim(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            revision=self.revision,
            retries=self.retries,
            row_count=self.row_count,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_backfill_claim(code: str, name: str) -> BackfillClaim:
    """Starts a backfill claim in status planned."""
    return BackfillClaim(
        code=code,
        name=name,
        null_ratio=0.0,
        revision=0,
        retries=0,
        row_count=0,
        score=0.0,
        status=BackfillClaimStatus.PLANNED,
    )


class BackfillClaimRule(Protocol):
    """A rule a backfill claim must pass. Check returns its problems, or none."""

    def check(self, item: BackfillClaim) -> list[str]: ...


@dataclass
class BackfillClaimCodeLengthRule:
    max_length: int

    def check(self, item: BackfillClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillClaimRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BackfillClaim) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class BackfillClaimNameLengthRule:
    max_length: int

    def check(self, item: BackfillClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillClaimRequiredNameRule:
    message: str

    def check(self, item: BackfillClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillClaimValidator:
    """Runs every rule of a backfill claim."""

    rules: list[BackfillClaimRule]

    def validate(self, item: BackfillClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_claim_validator() -> BackfillClaimValidator:
    return BackfillClaimValidator(
        rules=[BackfillClaimCodeLengthRule(max_length=120), BackfillClaimRowCountRangeRule(min=16, max=32), BackfillClaimNameLengthRule(max_length=32), BackfillClaimRequiredNameRule(message="backfill claim needs an entry")],
    )


@dataclass
class BackfillClaimReport:
    """Totals of backfill claims by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_backfill_claim_report(title: str, items: list[BackfillClaim], clock: Clock) -> BackfillClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return BackfillClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def backfill_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_backfill_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def backfill_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15607.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15607.0:
            break
        spent += amount
        accepted += 1
    return accepted
