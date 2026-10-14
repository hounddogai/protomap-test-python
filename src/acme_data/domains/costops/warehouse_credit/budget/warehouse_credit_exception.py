"""Warehouse credit exceptions: the record, its validation rules, views, reports, and policies."""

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


class WarehouseCreditExceptionStatus(StrEnum):
    """Where a warehouse credit exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WarehouseCreditException:
    """A warehouse credit exception as the warehouse credit team keeps it."""

    code: str
    title: str
    freshness_hours: int
    expires_at: int
    notes: str
    amount: float
    score: float
    checksum: str
    floor_value: float
    status: WarehouseCreditExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditExceptionStatus) -> bool:
        match self.status:
            case WarehouseCreditExceptionStatus.IDLE:
                match next_:
                    case WarehouseCreditExceptionStatus.READY:
                        return True
                return False
            case WarehouseCreditExceptionStatus.WARMING:
                match next_:
                    case WarehouseCreditExceptionStatus.DRAINING:
                        return True
                return False
            case WarehouseCreditExceptionStatus.READY:
                return next_ == WarehouseCreditExceptionStatus.DRAINING
            case WarehouseCreditExceptionStatus.DRAINING:
                return next_ == WarehouseCreditExceptionStatus.STOPPED
        return False

    def move_to(self, next_: WarehouseCreditExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'warehouse credit exception'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.expires_at) + float(self.freshness_hours), 2)

    def copy(self) -> WarehouseCreditException:
        return WarehouseCreditException(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            expires_at=self.expires_at,
            notes=self.notes,
            amount=self.amount,
            score=self.score,
            checksum=self.checksum,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_warehouse_credit_exception(code: str, title: str) -> WarehouseCreditException:
    """Starts a warehouse credit exception in status idle."""
    return WarehouseCreditException(
        code=code,
        title=title,
        freshness_hours=0,
        expires_at=0,
        notes="",
        amount=0.0,
        score=0.0,
        checksum="",
        floor_value=0.0,
        status=WarehouseCreditExceptionStatus.IDLE,
    )


class WarehouseCreditExceptionRule(Protocol):
    """A rule a warehouse credit exception must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditException) -> list[str]: ...


@dataclass
class WarehouseCreditExceptionCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditExceptionRequiredTitleRule:
    message: str

    def check(self, item: WarehouseCreditException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditExceptionFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditException) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditExceptionAmountRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditException) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditExceptionNotesLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditException) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditExceptionScoreRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditException) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditExceptionValidator:
    """Runs every rule of a warehouse credit exception."""

    rules: list[WarehouseCreditExceptionRule]

    def validate(self, item: WarehouseCreditException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_exception_validator() -> WarehouseCreditExceptionValidator:
    return WarehouseCreditExceptionValidator(
        rules=[WarehouseCreditExceptionCodeLengthRule(max_length=16), WarehouseCreditExceptionRequiredTitleRule(message="warehouse credit exception needs a value"), WarehouseCreditExceptionFreshnessHoursRangeRule(min=80, max=80), WarehouseCreditExceptionAmountRangeRule(min=5.2, max=3202.7), WarehouseCreditExceptionNotesLengthRule(max_length=3600), WarehouseCreditExceptionScoreRangeRule(min=8.7, max=4943.0)],
    )


@dataclass
class WarehouseCreditExceptionView:
    """How screens and exports show a warehouse credit exception."""

    code: str
    title: str
    freshness_hours_text: str
    expires_at: str
    notes: str
    amount_text: str
    score: str
    checksum_text: str
    floor_value_text: str
    status_label: str


def to_warehouse_credit_exception_view(item: WarehouseCreditException) -> WarehouseCreditExceptionView:
    return WarehouseCreditExceptionView(
        code=item.code,
        title=item.title,
        freshness_hours_text=str(item.freshness_hours),
        expires_at=str(item.expires_at),
        notes=item.notes,
        amount_text=format(item.amount, ".2f"),
        score=format(item.score, ".2f"),
        checksum_text=item.checksum,
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_exception_views(
    items: list[WarehouseCreditException],
) -> list[WarehouseCreditExceptionView]:
    views: list[WarehouseCreditExceptionView] = []
    for item in items:
        views.append(to_warehouse_credit_exception_view(item))
    return views


def sum_warehouse_credit_exception_view(view: WarehouseCreditExceptionView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_expires_at = int(view.expires_at)
    parsed_amount = float(view.amount_text)
    return float(parsed_freshness_hours) + float(parsed_expires_at) + parsed_amount


@dataclass
class WarehouseCreditExceptionReport:
    """Totals of warehouse credit exceptions by title."""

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


def build_warehouse_credit_exception_report(
    title: str,
    items: list[WarehouseCreditException],
    clock: Clock,
) -> WarehouseCreditExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_warehouse_credit_exception_code(code: str) -> str:
    """Puts a warehouse credit exception code in its canonical WCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCE-"):
        return clean
    return f"WCE-{clean.replace(' ', '-')}"


def warehouse_credit_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
