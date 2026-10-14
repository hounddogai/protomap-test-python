"""Lenient quarantine preferences: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LenientQuarantinePreferenceStatus(StrEnum):
    """Where a lenient quarantine preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientQuarantinePreference:
    """A lenient quarantine preference. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    currency: str
    archived: bool
    model_id: str
    score: float
    status: LenientQuarantinePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQuarantinePreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientQuarantinePreferenceStatus) -> bool:
        match self.status:
            case LenientQuarantinePreferenceStatus.DRAFT:
                return next_ == LenientQuarantinePreferenceStatus.ACTIVE or next_ == LenientQuarantinePreferenceStatus.CLOSED
            case LenientQuarantinePreferenceStatus.PENDING:
                return next_ == LenientQuarantinePreferenceStatus.ACTIVE or next_ == LenientQuarantinePreferenceStatus.SUSPENDED
            case LenientQuarantinePreferenceStatus.ACTIVE:
                match next_:
                    case LenientQuarantinePreferenceStatus.SUSPENDED | LenientQuarantinePreferenceStatus.CLOSED:
                        return True
                return False
            case LenientQuarantinePreferenceStatus.SUSPENDED:
                return next_ == LenientQuarantinePreferenceStatus.CLOSED
        return False

    def move_to(self, next_: LenientQuarantinePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient quarantine preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient quarantine preference'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LenientQuarantinePreference:
        return LenientQuarantinePreference(
            code=self.code,
            name=self.name,
            visible=self.visible,
            currency=self.currency,
            archived=self.archived,
            model_id=self.model_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_quarantine_preference(code: str, name: str) -> LenientQuarantinePreference:
    """Starts a lenient quarantine preference in status draft."""
    return LenientQuarantinePreference(
        code=code,
        name=name,
        visible=False,
        currency="",
        archived=False,
        model_id="",
        score=0.0,
        status=LenientQuarantinePreferenceStatus.DRAFT,
    )


class LenientQuarantinePreferenceRule(Protocol):
    """A rule a lenient quarantine preference must pass. Check returns its problems, or none."""

    def check(self, item: LenientQuarantinePreference) -> list[str]: ...


@dataclass
class LenientQuarantinePreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientQuarantinePreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class LenientQuarantinePreferenceRequiredNameRule:
    message: str

    def check(self, item: LenientQuarantinePreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientQuarantinePreferenceCurrencyLengthRule:
    max_length: int

    def check(self, item: LenientQuarantinePreference) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientQuarantinePreferenceValidator:
    """Runs every rule of a lenient quarantine preference."""

    rules: list[LenientQuarantinePreferenceRule]

    def validate(self, item: LenientQuarantinePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientQuarantinePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientQuarantinePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_quarantine_preference_validator() -> LenientQuarantinePreferenceValidator:
    return LenientQuarantinePreferenceValidator(
        rules=[LenientQuarantinePreferenceAllowedCodeRule(allowed=[]), LenientQuarantinePreferenceRequiredNameRule(message="lenient quarantine preference needs an entry"), LenientQuarantinePreferenceCurrencyLengthRule(max_length=1000)],
    )


def lenient_quarantine_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def lenient_quarantine_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
