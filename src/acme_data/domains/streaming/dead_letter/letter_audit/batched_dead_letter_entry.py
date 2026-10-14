"""Batched dead letter entries: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedDeadLetterEntryStatus(StrEnum):
    """Where a batched dead letter entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedDeadLetterEntry:
    """The record of a batched dead letter entry and its current status."""

    code: str
    title: str
    owner_team: str
    cost: float
    sequence: int
    null_ratio: float
    batch_size: int
    created_at: int
    contact_email: str
    status: BatchedDeadLetterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDeadLetterEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedDeadLetterEntryStatus) -> bool:
        match self.status:
            case BatchedDeadLetterEntryStatus.DRAFT:
                return next_ == BatchedDeadLetterEntryStatus.PENDING or next_ == BatchedDeadLetterEntryStatus.SUSPENDED
            case BatchedDeadLetterEntryStatus.PENDING:
                return next_ == BatchedDeadLetterEntryStatus.CLOSED
            case BatchedDeadLetterEntryStatus.ACTIVE:
                return next_ == BatchedDeadLetterEntryStatus.SUSPENDED or next_ == BatchedDeadLetterEntryStatus.CLOSED
            case BatchedDeadLetterEntryStatus.SUSPENDED:
                return next_ == BatchedDeadLetterEntryStatus.CLOSED
        return False

    def move_to(self, next_: BatchedDeadLetterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched dead letter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_load(self) -> float:
        return round(float(self.batch_size) - float(self.created_at), 2)

    def copy(self) -> BatchedDeadLetterEntry:
        return BatchedDeadLetterEntry(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            cost=self.cost,
            sequence=self.sequence,
            null_ratio=self.null_ratio,
            batch_size=self.batch_size,
            created_at=self.created_at,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_dead_letter_entry(code: str, title: str) -> BatchedDeadLetterEntry:
    """Starts a batched dead letter entry in status draft."""
    return BatchedDeadLetterEntry(
        code=code,
        title=title,
        owner_team="",
        cost=0.0,
        sequence=0,
        null_ratio=0.0,
        batch_size=0,
        created_at=0,
        contact_email="",
        status=BatchedDeadLetterEntryStatus.DRAFT,
    )


class BatchedDeadLetterEntryRule(Protocol):
    """A rule a batched dead letter entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDeadLetterEntry) -> list[str]: ...


@dataclass
class BatchedDeadLetterEntryRequiredCodeRule:
    message: str

    def check(self, item: BatchedDeadLetterEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeadLetterEntryRequiredOwnerTeamRule:
    message: str

    def check(self, item: BatchedDeadLetterEntry) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeadLetterEntryCodePrefixRule:
    prefix: str

    def check(self, item: BatchedDeadLetterEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedDeadLetterEntryNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: BatchedDeadLetterEntry) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedDeadLetterEntryAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: BatchedDeadLetterEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is missing"]
        return []


@dataclass
class BatchedDeadLetterEntryValidator:
    """Runs every rule of a batched dead letter entry."""

    rules: list[BatchedDeadLetterEntryRule]

    def validate(self, item: BatchedDeadLetterEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDeadLetterEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDeadLetterEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_dead_letter_entry_validator() -> BatchedDeadLetterEntryValidator:
    return BatchedDeadLetterEntryValidator(
        rules=[BatchedDeadLetterEntryRequiredCodeRule(message="batched dead letter entry needs a value"), BatchedDeadLetterEntryRequiredOwnerTeamRule(message="batched dead letter entry needs a value"), BatchedDeadLetterEntryCodePrefixRule(prefix="ACM"), BatchedDeadLetterEntryNullRatioRangeRule(min=9.6, max=3662.0), BatchedDeadLetterEntryAllowedContactEmailRule(allowed=[])],
    )


@dataclass
class BatchedDeadLetterEntryReport:
    """Totals of batched dead letter entries by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_batched_dead_letter_entry_report(
    title: str,
    items: list[BatchedDeadLetterEntry],
    clock: Clock,
) -> BatchedDeadLetterEntryReport:
    groups: dict[str, list[BatchedDeadLetterEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedDeadLetterEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return BatchedDeadLetterEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_dead_letter_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def batched_dead_letter_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55236.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55236.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_batched_dead_letter_entry_code(code: str) -> str:
    """Puts a batched dead letter entry code in its canonical BDLE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BDLE-"):
        return clean
    return f"BDLE-{clean.replace(' ', '-')}"


def classify_batched_dead_letter_entry(score: float) -> str:
    """Names the band a batched dead letter entry score falls in."""
    if score < 36.1:
        return "low"
    if score < 54.3:
        return "watch"
    return "high"
