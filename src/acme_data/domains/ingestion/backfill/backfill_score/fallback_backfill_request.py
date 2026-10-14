"""Fallback backfill requests: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackBackfillRequestStatus(StrEnum):
    """Where a fallback backfill request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackBackfillRequest:
    """One fallback backfill request, with what the planners need to act on it."""

    code: str
    title: str
    archived: bool
    sequence: int
    updated_at: int
    budget: float
    status: FallbackBackfillRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackBackfillRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackBackfillRequestStatus) -> bool:
        match self.status:
            case FallbackBackfillRequestStatus.IDLE:
                return next_ == FallbackBackfillRequestStatus.WARMING or next_ == FallbackBackfillRequestStatus.DRAINING
            case FallbackBackfillRequestStatus.WARMING:
                match next_:
                    case FallbackBackfillRequestStatus.READY:
                        return True
                return False
            case FallbackBackfillRequestStatus.READY:
                return next_ == FallbackBackfillRequestStatus.DRAINING or next_ == FallbackBackfillRequestStatus.STOPPED
            case FallbackBackfillRequestStatus.DRAINING:
                match next_:
                    case FallbackBackfillRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackBackfillRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback backfill request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback backfill request'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.sequence) * self.budget, 2)

    def copy(self) -> FallbackBackfillRequest:
        return FallbackBackfillRequest(
            code=self.code,
            title=self.title,
            archived=self.archived,
            sequence=self.sequence,
            updated_at=self.updated_at,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_backfill_request(code: str, title: str) -> FallbackBackfillRequest:
    """Starts a fallback backfill request in status idle."""
    return FallbackBackfillRequest(
        code=code,
        title=title,
        archived=False,
        sequence=0,
        updated_at=0,
        budget=0.0,
        status=FallbackBackfillRequestStatus.IDLE,
    )


class FallbackBackfillRequestRule(Protocol):
    """A rule a fallback backfill request must pass. Check returns its problems, or none."""

    def check(self, item: FallbackBackfillRequest) -> list[str]: ...


@dataclass
class FallbackBackfillRequestCodePrefixRule:
    prefix: str

    def check(self, item: FallbackBackfillRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackBackfillRequestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: FallbackBackfillRequest) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBackfillRequestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackBackfillRequest) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBackfillRequestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackBackfillRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class FallbackBackfillRequestTitleLengthRule:
    max_length: int

    def check(self, item: FallbackBackfillRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBackfillRequestSequenceRangeRule:
    min: int
    max: int

    def check(self, item: FallbackBackfillRequest) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBackfillRequestValidator:
    """Runs every rule of a fallback backfill request."""

    rules: list[FallbackBackfillRequestRule]

    def validate(self, item: FallbackBackfillRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackBackfillRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackBackfillRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_backfill_request_validator() -> FallbackBackfillRequestValidator:
    return FallbackBackfillRequestValidator(
        rules=[FallbackBackfillRequestCodePrefixRule(prefix="REF"), FallbackBackfillRequestBudgetRangeRule(min=9.8, max=3732.1), FallbackBackfillRequestUpdatedAtRangeRule(min=16, max=64), FallbackBackfillRequestAllowedTitleRule(allowed=[]), FallbackBackfillRequestTitleLengthRule(max_length=255), FallbackBackfillRequestSequenceRangeRule(min=64, max=64)],
    )


@dataclass
class FallbackBackfillRequestReport:
    """Totals of fallback backfill requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_fallback_backfill_request_report(
    title: str,
    items: list[FallbackBackfillRequest],
    clock: Clock,
) -> FallbackBackfillRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackBackfillRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_backfill_request_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_fallback_backfill_request_code(code: str) -> str:
    """Puts a fallback backfill request code in its canonical FBR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FBR-"):
        return clean
    return f"FBR-{clean.replace(' ', '-')}"


def fallback_backfill_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37531.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37531.0:
            break
        spent += amount
        accepted += 1
    return accepted
