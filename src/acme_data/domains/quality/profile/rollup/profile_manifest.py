"""Profile manifests: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ProfileManifestStatus(StrEnum):
    """Where a profile manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ProfileManifest:
    """A profile manifest. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    margin: float
    name: str
    feature_name: str
    freshness_hours: int
    row_count: int
    retries: int
    currency: str
    description: str
    status: ProfileManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ProfileManifestStatus) -> bool:
        match self.status:
            case ProfileManifestStatus.DRAFT:
                return next_ == ProfileManifestStatus.PENDING or next_ == ProfileManifestStatus.ACTIVE
            case ProfileManifestStatus.PENDING:
                return next_ == ProfileManifestStatus.SUSPENDED
            case ProfileManifestStatus.ACTIVE:
                match next_:
                    case ProfileManifestStatus.SUSPENDED:
                        return True
                return False
            case ProfileManifestStatus.SUSPENDED:
                return next_ == ProfileManifestStatus.CLOSED
        return False

    def move_to(self, next_: ProfileManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.freshness_hours) * self.margin, 2)

    def copy(self) -> ProfileManifest:
        return ProfileManifest(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            margin=self.margin,
            name=self.name,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            row_count=self.row_count,
            retries=self.retries,
            currency=self.currency,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_manifest(code: str, title: str) -> ProfileManifest:
    """Starts a profile manifest in status draft."""
    return ProfileManifest(
        code=code,
        title=title,
        sequence=0,
        margin=0.0,
        name="",
        feature_name="",
        freshness_hours=0,
        row_count=0,
        retries=0,
        currency="",
        description="",
        status=ProfileManifestStatus.DRAFT,
    )


class ProfileManifestRule(Protocol):
    """A rule a profile manifest must pass. Check returns its problems, or none."""

    def check(self, item: ProfileManifest) -> list[str]: ...


@dataclass
class ProfileManifestFeatureNameLengthRule:
    max_length: int

    def check(self, item: ProfileManifest) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileManifestRequiredNameRule:
    message: str

    def check(self, item: ProfileManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileManifestMarginRangeRule:
    min: float
    max: float

    def check(self, item: ProfileManifest) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ProfileManifestFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ProfileManifest) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ProfileManifestRequiredCodeRule:
    message: str

    def check(self, item: ProfileManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileManifestValidator:
    """Runs every rule of a profile manifest."""

    rules: list[ProfileManifestRule]

    def validate(self, item: ProfileManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_manifest_validator() -> ProfileManifestValidator:
    return ProfileManifestValidator(
        rules=[ProfileManifestFeatureNameLengthRule(max_length=80), ProfileManifestRequiredNameRule(message="profile manifest needs an entry"), ProfileManifestMarginRangeRule(min=6.4, max=1988.5), ProfileManifestFreshnessHoursRangeRule(min=64, max=255), ProfileManifestRequiredCodeRule(message="profile manifest needs this field")],
    )


def probe_profile_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def profile_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def profile_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
