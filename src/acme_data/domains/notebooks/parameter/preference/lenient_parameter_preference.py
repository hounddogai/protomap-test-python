"""Lenient parameter preferences: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LenientParameterPreferenceStatus(StrEnum):
    """Where a lenient parameter preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientParameterPreference:
    """One lenient parameter preference, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    feature_name: str
    cost: float
    ends_at: int
    approved: bool
    timezone: str
    external_ref: str
    status: LenientParameterPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientParameterPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientParameterPreferenceStatus) -> bool:
        match self.status:
            case LenientParameterPreferenceStatus.CREATED:
                match next_:
                    case LenientParameterPreferenceStatus.PUBLISHED:
                        return True
                return False
            case LenientParameterPreferenceStatus.VALIDATED:
                match next_:
                    case LenientParameterPreferenceStatus.PUBLISHED | LenientParameterPreferenceStatus.RETIRED:
                        return True
                return False
            case LenientParameterPreferenceStatus.PUBLISHED:
                return next_ == LenientParameterPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: LenientParameterPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient parameter preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) - self.cost, 2)

    def copy(self) -> LenientParameterPreference:
        return LenientParameterPreference(
            code=self.code,
            label=self.label,
            version=self.version,
            feature_name=self.feature_name,
            cost=self.cost,
            ends_at=self.ends_at,
            approved=self.approved,
            timezone=self.timezone,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_parameter_preference(code: str, label: str) -> LenientParameterPreference:
    """Starts a lenient parameter preference in status created."""
    return LenientParameterPreference(
        code=code,
        label=label,
        version=0,
        feature_name="",
        cost=0.0,
        ends_at=0,
        approved=False,
        timezone="",
        external_ref="",
        status=LenientParameterPreferenceStatus.CREATED,
    )


class LenientParameterPreferenceRule(Protocol):
    """A rule a lenient parameter preference must pass. Check returns its problems, or none."""

    def check(self, item: LenientParameterPreference) -> list[str]: ...


@dataclass
class LenientParameterPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: LenientParameterPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientParameterPreferenceApprovedGuardRule:
    limit: int

    def check(self, item: LenientParameterPreference) -> list[str]:
        if item.approved and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while approved"]
        return []


@dataclass
class LenientParameterPreferenceTimezoneLengthRule:
    max_length: int

    def check(self, item: LenientParameterPreference) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientParameterPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: LenientParameterPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientParameterPreferenceRequiredLabelRule:
    message: str

    def check(self, item: LenientParameterPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientParameterPreferenceRequiredCodeRule:
    message: str

    def check(self, item: LenientParameterPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientParameterPreferenceValidator:
    """Runs every rule of a lenient parameter preference."""

    rules: list[LenientParameterPreferenceRule]

    def validate(self, item: LenientParameterPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientParameterPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientParameterPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_parameter_preference_validator() -> LenientParameterPreferenceValidator:
    return LenientParameterPreferenceValidator(
        rules=[LenientParameterPreferenceCodePrefixRule(prefix="ACM"), LenientParameterPreferenceApprovedGuardRule(limit=3600), LenientParameterPreferenceTimezoneLengthRule(max_length=120), LenientParameterPreferenceLabelLengthRule(max_length=32), LenientParameterPreferenceRequiredLabelRule(message="lenient parameter preference needs an entry"), LenientParameterPreferenceRequiredCodeRule(message="lenient parameter preference needs an entry")],
    )


@dataclass
class LenientParameterPreferenceView:
    """How screens and exports show a lenient parameter preference."""

    code_text: str
    label_text: str
    version: str
    feature_name: str
    cost: str
    ends_at_text: str
    approved_text: str
    timezone: str
    external_ref: str
    status_label: str


def to_lenient_parameter_preference_view(item: LenientParameterPreference) -> LenientParameterPreferenceView:
    return LenientParameterPreferenceView(
        code_text=item.code,
        label_text=item.label,
        version=str(item.version),
        feature_name=item.feature_name,
        cost=format(item.cost, ".2f"),
        ends_at_text=str(item.ends_at),
        approved_text=f"{item.approved}",
        timezone=item.timezone,
        external_ref=truncate(item.external_ref, 40),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_parameter_preference_views(
    items: list[LenientParameterPreference],
) -> list[LenientParameterPreferenceView]:
    views: list[LenientParameterPreferenceView] = []
    for item in items:
        views.append(to_lenient_parameter_preference_view(item))
    return views


def sum_lenient_parameter_preference_view(view: LenientParameterPreferenceView) -> float:
    parsed_version = int(view.version)
    parsed_cost = float(view.cost)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_version) + parsed_cost + float(parsed_ends_at)


def lenient_parameter_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def lenient_parameter_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56213.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56213.0:
            break
        spent += amount
        accepted += 1
    return accepted
