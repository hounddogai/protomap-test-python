"""Chargeback records: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class ChargebackRecordStatus(StrEnum):
    """Where a chargeback record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackRecord:
    """A chargeback record as the chargeback team keeps it."""

    code: str
    label: str
    row_count: int
    limit: int
    budget: float
    contact_email: str
    category: str
    currency: str
    margin: float
    maximum: float
    rate: float
    status: ChargebackRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackRecordStatus) -> bool:
        match self.status:
            case ChargebackRecordStatus.REQUESTED:
                match next_:
                    case ChargebackRecordStatus.REVOKED:
                        return True
                return False
            case ChargebackRecordStatus.GRANTED:
                return next_ == ChargebackRecordStatus.REVOKED or next_ == ChargebackRecordStatus.EXPIRED
            case ChargebackRecordStatus.REVOKED:
                match next_:
                    case ChargebackRecordStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.limit) - self.margin, 2)

    def copy(self) -> ChargebackRecord:
        return ChargebackRecord(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            limit=self.limit,
            budget=self.budget,
            contact_email=self.contact_email,
            category=self.category,
            currency=self.currency,
            margin=self.margin,
            maximum=self.maximum,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_chargeback_record(code: str, label: str) -> ChargebackRecord:
    """Starts a chargeback record in status requested."""
    return ChargebackRecord(
        code=code,
        label=label,
        row_count=0,
        limit=0,
        budget=0.0,
        contact_email="",
        category="",
        currency="",
        margin=0.0,
        maximum=0.0,
        rate=0.0,
        status=ChargebackRecordStatus.REQUESTED,
    )


class ChargebackRecordRule(Protocol):
    """A rule a chargeback record must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackRecord) -> list[str]: ...


@dataclass
class ChargebackRecordBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackRecord) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ChargebackRecordLabelLengthRule:
    max_length: int

    def check(self, item: ChargebackRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackRecordRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackRecord) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ChargebackRecordRequiredCodeRule:
    message: str

    def check(self, item: ChargebackRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackRecordCategoryLengthRule:
    max_length: int

    def check(self, item: ChargebackRecord) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackRecordValidator:
    """Runs every rule of a chargeback record."""

    rules: list[ChargebackRecordRule]

    def validate(self, item: ChargebackRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_record_validator() -> ChargebackRecordValidator:
    return ChargebackRecordValidator(
        rules=[ChargebackRecordBudgetRangeRule(min=0.2, max=2104.9), ChargebackRecordLabelLengthRule(max_length=16), ChargebackRecordRowCountRangeRule(min=3600, max=86400), ChargebackRecordRequiredCodeRule(message="chargeback record needs a value"), ChargebackRecordCategoryLengthRule(max_length=32)],
    )


@dataclass
class ChargebackRecordView:
    """How screens and exports show a chargeback record."""

    code_text: str
    label_text: str
    row_count: str
    limit_text: str
    budget: str
    contact_email: str
    category: str
    currency: str
    margin: str
    maximum: str
    rate: str
    status_label: str


def to_chargeback_record_view(item: ChargebackRecord) -> ChargebackRecordView:
    return ChargebackRecordView(
        code_text=item.code,
        label_text=truncate(item.label, 64),
        row_count=str(item.row_count),
        limit_text=str(item.limit),
        budget=format(item.budget, ".2f"),
        contact_email=truncate(item.contact_email, 64),
        category=truncate(item.category, 64),
        currency=item.currency,
        margin=format(item.margin, ".2f"),
        maximum=format(item.maximum, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_record_views(items: list[ChargebackRecord]) -> list[ChargebackRecordView]:
    views: list[ChargebackRecordView] = []
    for item in items:
        views.append(to_chargeback_record_view(item))
    return views


def sum_chargeback_record_view(view: ChargebackRecordView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_limit = int(view.limit_text)
    parsed_budget = float(view.budget)
    return float(parsed_row_count) + float(parsed_limit) + parsed_budget


def chargeback_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89265.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89265.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_chargeback_record_code(code: str) -> str:
    """Puts a chargeback record code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def chargeback_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
