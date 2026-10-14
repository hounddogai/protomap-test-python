"""Rollback adjustments: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackAdjustmentStatus(StrEnum):
    """Where a rollback adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollbackAdjustment:
    """A rollback adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    duration_minutes: int
    column: str
    ceiling: float
    amount: float
    window_days: int
    title: str
    description: str
    watermark: int
    phone: str
    status: RollbackAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollbackAdjustmentStatus) -> bool:
        match self.status:
            case RollbackAdjustmentStatus.DRAFT:
                return next_ == RollbackAdjustmentStatus.PENDING or next_ == RollbackAdjustmentStatus.SUSPENDED
            case RollbackAdjustmentStatus.PENDING:
                match next_:
                    case RollbackAdjustmentStatus.SUSPENDED | RollbackAdjustmentStatus.CLOSED:
                        return True
                return False
            case RollbackAdjustmentStatus.ACTIVE:
                return next_ == RollbackAdjustmentStatus.SUSPENDED
            case RollbackAdjustmentStatus.SUSPENDED:
                match next_:
                    case RollbackAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(self.ceiling + float(self.watermark), 2)

    def copy(self) -> RollbackAdjustment:
        return RollbackAdjustment(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            column=self.column,
            ceiling=self.ceiling,
            amount=self.amount,
            window_days=self.window_days,
            title=self.title,
            description=self.description,
            watermark=self.watermark,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rollback_adjustment(code: str, name: str) -> RollbackAdjustment:
    """Starts a rollback adjustment in status draft."""
    return RollbackAdjustment(
        code=code,
        name=name,
        duration_minutes=0,
        column="",
        ceiling=0.0,
        amount=0.0,
        window_days=0,
        title="",
        description="",
        watermark=0,
        phone="",
        status=RollbackAdjustmentStatus.DRAFT,
    )


class RollbackAdjustmentRule(Protocol):
    """A rule a rollback adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RollbackAdjustment) -> list[str]: ...


@dataclass
class RollbackAdjustmentRequiredNameRule:
    message: str

    def check(self, item: RollbackAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: RollbackAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: RollbackAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: RollbackAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: RollbackAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackAdjustmentValidator:
    """Runs every rule of a rollback adjustment."""

    rules: list[RollbackAdjustmentRule]

    def validate(self, item: RollbackAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_adjustment_validator() -> RollbackAdjustmentValidator:
    return RollbackAdjustmentValidator(
        rules=[RollbackAdjustmentRequiredNameRule(message="rollback adjustment needs a value"), RollbackAdjustmentTitleLengthRule(max_length=16), RollbackAdjustmentNameLengthRule(max_length=120), RollbackAdjustmentCodeLengthRule(max_length=64), RollbackAdjustmentCodePrefixRule(prefix="REF")],
    )


@dataclass
class RollbackAdjustmentReport:
    """Totals of rollback adjustments by name."""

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


def build_rollback_adjustment_report(
    title: str,
    items: list[RollbackAdjustment],
    clock: Clock,
) -> RollbackAdjustmentReport:
    groups: dict[str, list[RollbackAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollbackAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return RollbackAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def rollback_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46604.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46604.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rollback_adjustment_code(code: str) -> str:
    """Puts a rollback adjustment code in its canonical RA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RA-"):
        return clean
    return f"RA-{clean.replace(' ', '-')}"


def merge_rollback_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
