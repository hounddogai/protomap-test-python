"""Tiered expectation exceptions: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredExpectationExceptionStatus(StrEnum):
    """Where a tiered expectation exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredExpectationException:
    """One tiered expectation exception, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    archived: bool
    weight: float
    contact_email: str
    starts_at: int
    sequence: int
    drift: float
    status: TieredExpectationExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExpectationExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredExpectationExceptionStatus) -> bool:
        match self.status:
            case TieredExpectationExceptionStatus.REQUESTED:
                match next_:
                    case TieredExpectationExceptionStatus.GRANTED | TieredExpectationExceptionStatus.EXPIRED:
                        return True
                return False
            case TieredExpectationExceptionStatus.GRANTED:
                return next_ == TieredExpectationExceptionStatus.REVOKED or next_ == TieredExpectationExceptionStatus.EXPIRED
            case TieredExpectationExceptionStatus.REVOKED:
                return next_ == TieredExpectationExceptionStatus.EXPIRED
        return False

    def move_to(self, next_: TieredExpectationExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered expectation exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered expectation exception'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.drift + float(self.starts_at), 2)

    def copy(self) -> TieredExpectationException:
        return TieredExpectationException(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            archived=self.archived,
            weight=self.weight,
            contact_email=self.contact_email,
            starts_at=self.starts_at,
            sequence=self.sequence,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_expectation_exception(code: str, name: str) -> TieredExpectationException:
    """Starts a tiered expectation exception in status requested."""
    return TieredExpectationException(
        code=code,
        name=name,
        row_count=0,
        archived=False,
        weight=0.0,
        contact_email="",
        starts_at=0,
        sequence=0,
        drift=0.0,
        status=TieredExpectationExceptionStatus.REQUESTED,
    )


class TieredExpectationExceptionRule(Protocol):
    """A rule a tiered expectation exception must pass. Check returns its problems, or none."""

    def check(self, item: TieredExpectationException) -> list[str]: ...


@dataclass
class TieredExpectationExceptionRequiredContactEmailRule:
    message: str

    def check(self, item: TieredExpectationException) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExpectationExceptionRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TieredExpectationException) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class TieredExpectationExceptionRequiredCodeRule:
    message: str

    def check(self, item: TieredExpectationException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExpectationExceptionArchivedGuardRule:
    limit: int

    def check(self, item: TieredExpectationException) -> list[str]:
        if item.archived and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredExpectationExceptionSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TieredExpectationException) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredExpectationExceptionValidator:
    """Runs every rule of a tiered expectation exception."""

    rules: list[TieredExpectationExceptionRule]

    def validate(self, item: TieredExpectationException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredExpectationException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExpectationException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_expectation_exception_validator() -> TieredExpectationExceptionValidator:
    return TieredExpectationExceptionValidator(
        rules=[TieredExpectationExceptionRequiredContactEmailRule(message="tiered expectation exception needs a value"), TieredExpectationExceptionRowCountRangeRule(min=32, max=64), TieredExpectationExceptionRequiredCodeRule(message="tiered expectation exception needs this field"), TieredExpectationExceptionArchivedGuardRule(limit=3600), TieredExpectationExceptionSequenceRangeRule(min=80, max=86400)],
    )


@dataclass
class TieredExpectationExceptionView:
    """How screens and exports show a tiered expectation exception."""

    code: str
    name: str
    row_count: str
    archived: str
    weight: str
    contact_email: str
    starts_at: str
    sequence: str
    drift: str
    status_label: str


def to_tiered_expectation_exception_view(item: TieredExpectationException) -> TieredExpectationExceptionView:
    return TieredExpectationExceptionView(
        code=item.code,
        name=truncate(item.name, 40),
        row_count=str(item.row_count),
        archived=f"{item.archived}",
        weight=format(item.weight, ".2f"),
        contact_email=item.contact_email,
        starts_at=str(item.starts_at),
        sequence=str(item.sequence),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_expectation_exception_views(
    items: list[TieredExpectationException],
) -> list[TieredExpectationExceptionView]:
    views: list[TieredExpectationExceptionView] = []
    for item in items:
        views.append(to_tiered_expectation_exception_view(item))
    return views


def sum_tiered_expectation_exception_view(view: TieredExpectationExceptionView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_weight = float(view.weight)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_row_count) + parsed_weight + float(parsed_starts_at)


@dataclass
class TieredExpectationExceptionReport:
    """Totals of tiered expectation exceptions by name."""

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


def build_tiered_expectation_exception_report(
    title: str,
    items: list[TieredExpectationException],
    clock: Clock,
) -> TieredExpectationExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredExpectationExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_expectation_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_expectation_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_tiered_expectation_exception_code(code: str) -> str:
    """Puts a tiered expectation exception code in its canonical TEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TEE-"):
        return clean
    return f"TEE-{clean.replace(' ', '-')}"


def probe_tiered_expectation_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-expectation-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
