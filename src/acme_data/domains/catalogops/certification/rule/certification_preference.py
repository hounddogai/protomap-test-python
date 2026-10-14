"""Certification preferences: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CertificationPreferenceStatus(StrEnum):
    """Where a certification preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CertificationPreference:
    """A certification preference. Its code is unique within a tenant."""

    code: str
    name: str
    sample_rate: float
    window_days: int
    country: str
    owner_id: str
    locale: str
    region: str
    source: str
    checksum: str
    budget: float
    status: CertificationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationPreferenceStatus) -> bool:
        match self.status:
            case CertificationPreferenceStatus.CREATED:
                match next_:
                    case CertificationPreferenceStatus.PUBLISHED:
                        return True
                return False
            case CertificationPreferenceStatus.VALIDATED:
                return next_ == CertificationPreferenceStatus.RETIRED
            case CertificationPreferenceStatus.PUBLISHED:
                return next_ == CertificationPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: CertificationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_exposure(self) -> float:
        return round(self.budget - self.sample_rate, 2)

    def copy(self) -> CertificationPreference:
        return CertificationPreference(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            country=self.country,
            owner_id=self.owner_id,
            locale=self.locale,
            region=self.region,
            source=self.source,
            checksum=self.checksum,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_certification_preference(code: str, name: str) -> CertificationPreference:
    """Starts a certification preference in status created."""
    return CertificationPreference(
        code=code,
        name=name,
        sample_rate=0.0,
        window_days=0,
        country="",
        owner_id="",
        locale="",
        region="",
        source="",
        checksum="",
        budget=0.0,
        status=CertificationPreferenceStatus.CREATED,
    )


class CertificationPreferenceRule(Protocol):
    """A rule a certification preference must pass. Check returns its problems, or none."""

    def check(self, item: CertificationPreference) -> list[str]: ...


@dataclass
class CertificationPreferenceAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: CertificationPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is unknown"]
        return []


@dataclass
class CertificationPreferenceOwnerIdLengthRule:
    max_length: int

    def check(self, item: CertificationPreference) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: CertificationPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationPreferenceRequiredOwnerIdRule:
    message: str

    def check(self, item: CertificationPreference) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationPreferenceRequiredNameRule:
    message: str

    def check(self, item: CertificationPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationPreferenceValidator:
    """Runs every rule of a certification preference."""

    rules: list[CertificationPreferenceRule]

    def validate(self, item: CertificationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_preference_validator() -> CertificationPreferenceValidator:
    return CertificationPreferenceValidator(
        rules=[CertificationPreferenceAllowedOwnerIdRule(allowed=["strict", "fallback", "default"]), CertificationPreferenceOwnerIdLengthRule(max_length=1000), CertificationPreferenceCodePrefixRule(prefix="X"), CertificationPreferenceRequiredOwnerIdRule(message="certification preference needs an entry"), CertificationPreferenceRequiredNameRule(message="certification preference needs this field")],
    )


@dataclass
class CertificationPreferenceView:
    """How screens and exports show a certification preference."""

    code_text: str
    name: str
    sample_rate: str
    window_days_text: str
    country: str
    owner_id: str
    locale: str
    region: str
    source: str
    checksum: str
    budget_text: str
    status_label: str


def to_certification_preference_view(item: CertificationPreference) -> CertificationPreferenceView:
    return CertificationPreferenceView(
        code_text=truncate(item.code, 120),
        name=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        window_days_text=str(item.window_days),
        country=item.country,
        owner_id=truncate(item.owner_id, 40),
        locale=item.locale,
        region=item.region,
        source=item.source,
        checksum=item.checksum,
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_certification_preference_views(items: list[CertificationPreference]) -> list[CertificationPreferenceView]:
    views: list[CertificationPreferenceView] = []
    for item in items:
        views.append(to_certification_preference_view(item))
    return views


def sum_certification_preference_view(view: CertificationPreferenceView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_window_days = int(view.window_days_text)
    parsed_budget = float(view.budget_text)
    return parsed_sample_rate + float(parsed_window_days) + parsed_budget


def certification_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def certification_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98110.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98110.0:
            break
        spent += amount
        accepted += 1
    return accepted


def certification_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_certification_preference(score: float) -> str:
    """Names the band a certification preference score falls in."""
    if score < 6.5:
        return "critical"
    if score < 21.2:
        return "ok"
    if score < 41.4:
        return "medium"
    if score < 65.7:
        return "high"
    return "elevated"
