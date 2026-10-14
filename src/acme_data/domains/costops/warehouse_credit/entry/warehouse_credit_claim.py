"""Warehouse credit claims: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditClaimStatus(StrEnum):
    """Where a warehouse credit claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditClaim:
    """One warehouse credit claim, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    quantity: int
    sample_rate: float
    job_id: str
    attempts: int
    row_count: int
    status: WarehouseCreditClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditClaimStatus) -> bool:
        match self.status:
            case WarehouseCreditClaimStatus.DRAFT:
                return next_ == WarehouseCreditClaimStatus.SUSPENDED
            case WarehouseCreditClaimStatus.PENDING:
                return next_ == WarehouseCreditClaimStatus.ACTIVE
            case WarehouseCreditClaimStatus.ACTIVE:
                match next_:
                    case WarehouseCreditClaimStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditClaimStatus.SUSPENDED:
                match next_:
                    case WarehouseCreditClaimStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.quantity) - float(self.row_count), 2)

    def copy(self) -> WarehouseCreditClaim:
        return WarehouseCreditClaim(
            code=self.code,
            name=self.name,
            locale=self.locale,
            quantity=self.quantity,
            sample_rate=self.sample_rate,
            job_id=self.job_id,
            attempts=self.attempts,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_warehouse_credit_claim(code: str, name: str) -> WarehouseCreditClaim:
    """Starts a warehouse credit claim in status draft."""
    return WarehouseCreditClaim(
        code=code,
        name=name,
        locale="",
        quantity=0,
        sample_rate=0.0,
        job_id="",
        attempts=0,
        row_count=0,
        status=WarehouseCreditClaimStatus.DRAFT,
    )


class WarehouseCreditClaimRule(Protocol):
    """A rule a warehouse credit claim must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditClaim) -> list[str]: ...


@dataclass
class WarehouseCreditClaimNameLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditClaimRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditClaim) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditClaimAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditClaim) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditClaimLocaleLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditClaim) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditClaimRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditClaimValidator:
    """Runs every rule of a warehouse credit claim."""

    rules: list[WarehouseCreditClaimRule]

    def validate(self, item: WarehouseCreditClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_claim_validator() -> WarehouseCreditClaimValidator:
    return WarehouseCreditClaimValidator(
        rules=[WarehouseCreditClaimNameLengthRule(max_length=32), WarehouseCreditClaimRowCountRangeRule(min=16, max=1000), WarehouseCreditClaimAttemptsRangeRule(min=16, max=3600), WarehouseCreditClaimLocaleLengthRule(max_length=120), WarehouseCreditClaimRequiredCodeRule(message="warehouse credit claim needs this field")],
    )


@dataclass
class WarehouseCreditClaimView:
    """How screens and exports show a warehouse credit claim."""

    code: str
    name: str
    locale: str
    quantity: str
    sample_rate: str
    job_id: str
    attempts: str
    row_count_text: str
    status_label: str


def to_warehouse_credit_claim_view(item: WarehouseCreditClaim) -> WarehouseCreditClaimView:
    return WarehouseCreditClaimView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 80),
        locale=item.locale,
        quantity=str(item.quantity),
        sample_rate=format(item.sample_rate, ".2f"),
        job_id=truncate(item.job_id, 64),
        attempts=str(item.attempts),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_claim_views(items: list[WarehouseCreditClaim]) -> list[WarehouseCreditClaimView]:
    views: list[WarehouseCreditClaimView] = []
    for item in items:
        views.append(to_warehouse_credit_claim_view(item))
    return views


def sum_warehouse_credit_claim_view(view: WarehouseCreditClaimView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_sample_rate = float(view.sample_rate)
    parsed_attempts = int(view.attempts)
    return float(parsed_quantity) + parsed_sample_rate + float(parsed_attempts)


@dataclass
class WarehouseCreditClaimReport:
    """Totals of warehouse credit claims by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_warehouse_credit_claim_report(
    title: str,
    items: list[WarehouseCreditClaim],
    clock: Clock,
) -> WarehouseCreditClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def warehouse_credit_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84093.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84093.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_warehouse_credit_claim_code(code: str) -> str:
    """Puts a warehouse credit claim code in its canonical WCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCC-"):
        return clean
    return f"WCC-{clean.replace(' ', '-')}"


def classify_warehouse_credit_claim(score: float) -> str:
    """Names the band a warehouse credit claim score falls in."""
    if score < 6.9:
        return "minimal"
    if score < 44.8:
        return "elevated"
    if score < 52.3:
        return "low"
    return "watch"
