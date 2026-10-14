"""Rolling check run exceptions: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingCheckRunExceptionStatus(StrEnum):
    """Where a rolling check run exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingCheckRunException:
    """A rolling check run exception. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    region: str
    cost: float
    capacity: int
    starts_at: int
    status: RollingCheckRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCheckRunExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingCheckRunExceptionStatus) -> bool:
        match self.status:
            case RollingCheckRunExceptionStatus.DRAFT:
                return next_ == RollingCheckRunExceptionStatus.SUSPENDED
            case RollingCheckRunExceptionStatus.PENDING:
                match next_:
                    case RollingCheckRunExceptionStatus.SUSPENDED | RollingCheckRunExceptionStatus.CLOSED:
                        return True
                return False
            case RollingCheckRunExceptionStatus.ACTIVE:
                match next_:
                    case RollingCheckRunExceptionStatus.CLOSED:
                        return True
                return False
            case RollingCheckRunExceptionStatus.SUSPENDED:
                match next_:
                    case RollingCheckRunExceptionStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCheckRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling check run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(self.cost * float(self.capacity), 2)

    def copy(self) -> RollingCheckRunException:
        return RollingCheckRunException(
            code=self.code,
            title=self.title,
            currency=self.currency,
            region=self.region,
            cost=self.cost,
            capacity=self.capacity,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_check_run_exception(code: str, title: str) -> RollingCheckRunException:
    """Starts a rolling check run exception in status draft."""
    return RollingCheckRunException(
        code=code,
        title=title,
        currency="",
        region="",
        cost=0.0,
        capacity=0,
        starts_at=0,
        status=RollingCheckRunExceptionStatus.DRAFT,
    )


class RollingCheckRunExceptionRule(Protocol):
    """A rule a rolling check run exception must pass. Check returns its problems, or none."""

    def check(self, item: RollingCheckRunException) -> list[str]: ...


@dataclass
class RollingCheckRunExceptionRequiredCurrencyRule:
    message: str

    def check(self, item: RollingCheckRunException) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCheckRunExceptionCodeLengthRule:
    max_length: int

    def check(self, item: RollingCheckRunException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCheckRunExceptionRegionLengthRule:
    max_length: int

    def check(self, item: RollingCheckRunException) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCheckRunExceptionCurrencyLengthRule:
    max_length: int

    def check(self, item: RollingCheckRunException) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCheckRunExceptionCodePrefixRule:
    prefix: str

    def check(self, item: RollingCheckRunException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingCheckRunExceptionValidator:
    """Runs every rule of a rolling check run exception."""

    rules: list[RollingCheckRunExceptionRule]

    def validate(self, item: RollingCheckRunException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingCheckRunException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCheckRunException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_check_run_exception_validator() -> RollingCheckRunExceptionValidator:
    return RollingCheckRunExceptionValidator(
        rules=[RollingCheckRunExceptionRequiredCurrencyRule(message="rolling check run exception needs this field"), RollingCheckRunExceptionCodeLengthRule(max_length=86400), RollingCheckRunExceptionRegionLengthRule(max_length=1000), RollingCheckRunExceptionCurrencyLengthRule(max_length=120), RollingCheckRunExceptionCodePrefixRule(prefix="OPS")],
    )


@dataclass
class RollingCheckRunExceptionView:
    """How screens and exports show a rolling check run exception."""

    code: str
    title: str
    currency_text: str
    region: str
    cost_text: str
    capacity_text: str
    starts_at: str
    status_label: str


def to_rolling_check_run_exception_view(item: RollingCheckRunException) -> RollingCheckRunExceptionView:
    return RollingCheckRunExceptionView(
        code=item.code,
        title=item.title,
        currency_text=truncate(item.currency, 64),
        region=item.region,
        cost_text=format(item.cost, ".2f"),
        capacity_text=str(item.capacity),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_check_run_exception_views(
    items: list[RollingCheckRunException],
) -> list[RollingCheckRunExceptionView]:
    views: list[RollingCheckRunExceptionView] = []
    for item in items:
        views.append(to_rolling_check_run_exception_view(item))
    return views


def sum_rolling_check_run_exception_view(view: RollingCheckRunExceptionView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_capacity = int(view.capacity_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_cost + float(parsed_capacity) + float(parsed_starts_at)


@dataclass
class RollingCheckRunExceptionReport:
    """Totals of rolling check run exceptions by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rolling_check_run_exception_report(
    title: str,
    items: list[RollingCheckRunException],
    clock: Clock,
) -> RollingCheckRunExceptionReport:
    groups: dict[str, list[RollingCheckRunException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingCheckRunException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return RollingCheckRunExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_check_run_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_rolling_check_run_exception(score: float) -> str:
    """Names the band a rolling check run exception score falls in."""
    if score < 24.1:
        return "minimal"
    if score < 77.4:
        return "elevated"
    return "high"


def rolling_check_run_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
