"""Consent exceptions: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class ConsentExceptionStatus(StrEnum):
    """Where a consent exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConsentException:
    """One consent exception, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    row_count: int
    region: str
    expires_at: int
    currency: str
    ratio: float
    locale: str
    name: str
    status: ConsentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConsentExceptionStatus) -> bool:
        match self.status:
            case ConsentExceptionStatus.REQUESTED:
                return next_ == ConsentExceptionStatus.EXPIRED
            case ConsentExceptionStatus.GRANTED:
                match next_:
                    case ConsentExceptionStatus.EXPIRED:
                        return True
                return False
            case ConsentExceptionStatus.REVOKED:
                return next_ == ConsentExceptionStatus.EXPIRED
        return False

    def move_to(self, next_: ConsentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(float(self.expires_at) - self.ratio, 2)

    def copy(self) -> ConsentException:
        return ConsentException(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            row_count=self.row_count,
            region=self.region,
            expires_at=self.expires_at,
            currency=self.currency,
            ratio=self.ratio,
            locale=self.locale,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_consent_exception(code: str, label: str) -> ConsentException:
    """Starts a consent exception in status requested."""
    return ConsentException(
        code=code,
        label=label,
        attempts=0,
        row_count=0,
        region="",
        expires_at=0,
        currency="",
        ratio=0.0,
        locale="",
        name="",
        status=ConsentExceptionStatus.REQUESTED,
    )


class ConsentExceptionRule(Protocol):
    """A rule a consent exception must pass. Check returns its problems, or none."""

    def check(self, item: ConsentException) -> list[str]: ...


@dataclass
class ConsentExceptionAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ConsentException) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ConsentExceptionAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ConsentException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is expired"]
        return []


@dataclass
class ConsentExceptionCurrencyLengthRule:
    max_length: int

    def check(self, item: ConsentException) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentExceptionRequiredLabelRule:
    message: str

    def check(self, item: ConsentException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentExceptionLabelLengthRule:
    max_length: int

    def check(self, item: ConsentException) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentExceptionValidator:
    """Runs every rule of a consent exception."""

    rules: list[ConsentExceptionRule]

    def validate(self, item: ConsentException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_exception_validator() -> ConsentExceptionValidator:
    return ConsentExceptionValidator(
        rules=[ConsentExceptionAttemptsRangeRule(min=16, max=120), ConsentExceptionAllowedCurrencyRule(allowed=[]), ConsentExceptionCurrencyLengthRule(max_length=86400), ConsentExceptionRequiredLabelRule(message="consent exception needs an entry"), ConsentExceptionLabelLengthRule(max_length=80)],
    )


@dataclass
class ConsentExceptionView:
    """How screens and exports show a consent exception."""

    code: str
    label: str
    attempts: str
    row_count: str
    region: str
    expires_at: str
    currency: str
    ratio: str
    locale: str
    name_text: str
    status_label: str


def to_consent_exception_view(item: ConsentException) -> ConsentExceptionView:
    return ConsentExceptionView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 120),
        attempts=str(item.attempts),
        row_count=str(item.row_count),
        region=item.region,
        expires_at=str(item.expires_at),
        currency=item.currency,
        ratio=format(item.ratio, ".2f"),
        locale=item.locale,
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_consent_exception_views(items: list[ConsentException]) -> list[ConsentExceptionView]:
    views: list[ConsentExceptionView] = []
    for item in items:
        views.append(to_consent_exception_view(item))
    return views


def sum_consent_exception_view(view: ConsentExceptionView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_row_count = int(view.row_count)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_attempts) + float(parsed_row_count) + float(parsed_expires_at)


def classify_consent_exception(score: float) -> str:
    """Names the band a consent exception score falls in."""
    if score < 52.5:
        return "watch"
    if score < 57.6:
        return "medium"
    if score < 89.3:
        return "critical"
    return "high"


def consent_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_consent_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consent_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56014.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56014.0:
            break
        spent += amount
        accepted += 1
    return accepted
