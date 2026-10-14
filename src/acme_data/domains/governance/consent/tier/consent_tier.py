"""Consent tiers: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ConsentTierStatus(StrEnum):
    """Where a consent tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsentTier:
    """A consent tier. Its code is unique within a tenant."""

    code: str
    name: str
    checksum: str
    expires_at: int
    version: int
    status: ConsentTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsentTierStatus) -> bool:
        match self.status:
            case ConsentTierStatus.PLANNED:
                match next_:
                    case ConsentTierStatus.IN_PROGRESS:
                        return True
                return False
            case ConsentTierStatus.SCHEDULED:
                match next_:
                    case ConsentTierStatus.IN_PROGRESS | ConsentTierStatus.CANCELLED:
                        return True
                return False
            case ConsentTierStatus.IN_PROGRESS:
                return next_ == ConsentTierStatus.COMPLETED or next_ == ConsentTierStatus.CANCELLED
            case ConsentTierStatus.COMPLETED:
                match next_:
                    case ConsentTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(float(self.expires_at) * float(self.version), 2)

    def copy(self) -> ConsentTier:
        return ConsentTier(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            expires_at=self.expires_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consent_tier(code: str, name: str) -> ConsentTier:
    """Starts a consent tier in status planned."""
    return ConsentTier(code=code, name=name, checksum="", expires_at=0, version=0, status=ConsentTierStatus.PLANNED)


class ConsentTierRule(Protocol):
    """A rule a consent tier must pass. Check returns its problems, or none."""

    def check(self, item: ConsentTier) -> list[str]: ...


@dataclass
class ConsentTierRequiredCodeRule:
    message: str

    def check(self, item: ConsentTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentTierVersionRangeRule:
    min: int
    max: int

    def check(self, item: ConsentTier) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ConsentTierRequiredNameRule:
    message: str

    def check(self, item: ConsentTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentTierCodePrefixRule:
    prefix: str

    def check(self, item: ConsentTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentTierCodeLengthRule:
    max_length: int

    def check(self, item: ConsentTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentTierValidator:
    """Runs every rule of a consent tier."""

    rules: list[ConsentTierRule]

    def validate(self, item: ConsentTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_tier_validator() -> ConsentTierValidator:
    return ConsentTierValidator(
        rules=[ConsentTierRequiredCodeRule(message="consent tier needs this field"), ConsentTierVersionRangeRule(min=16, max=1000), ConsentTierRequiredNameRule(message="consent tier needs this field"), ConsentTierCodePrefixRule(prefix="X"), ConsentTierCodeLengthRule(max_length=255)],
    )


@dataclass
class ConsentTierView:
    """How screens and exports show a consent tier."""

    code: str
    name_text: str
    checksum: str
    expires_at: str
    version: str
    status_label: str


def to_consent_tier_view(item: ConsentTier) -> ConsentTierView:
    return ConsentTierView(
        code=item.code,
        name_text=item.name,
        checksum=truncate(item.checksum, 40),
        expires_at=str(item.expires_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_consent_tier_views(items: list[ConsentTier]) -> list[ConsentTierView]:
    views: list[ConsentTierView] = []
    for item in items:
        views.append(to_consent_tier_view(item))
    return views


def sum_consent_tier_view(view: ConsentTierView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_version = int(view.version)
    return float(parsed_expires_at) + float(parsed_version)


def consent_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def consent_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_consent_tier(score: float) -> str:
    """Names the band a consent tier score falls in."""
    if score < 35.1:
        return "low"
    if score < 43.5:
        return "minimal"
    if score < 48.9:
        return "critical"
    if score < 56.5:
        return "high"
    return "elevated"


def probe_consent_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
