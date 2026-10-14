"""Default consumer lag profiles: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultConsumerLagProfileStatus(StrEnum):
    """Where a default consumer lag profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultConsumerLagProfile:
    """One default consumer lag profile, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    watermark: int
    rate: float
    attempts: int
    status: DefaultConsumerLagProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsumerLagProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsumerLagProfileStatus) -> bool:
        match self.status:
            case DefaultConsumerLagProfileStatus.REQUESTED:
                return next_ == DefaultConsumerLagProfileStatus.REVOKED
            case DefaultConsumerLagProfileStatus.GRANTED:
                match next_:
                    case DefaultConsumerLagProfileStatus.REVOKED:
                        return True
                return False
            case DefaultConsumerLagProfileStatus.REVOKED:
                match next_:
                    case DefaultConsumerLagProfileStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultConsumerLagProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consumer lag profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.rate - float(self.attempts), 2)

    def copy(self) -> DefaultConsumerLagProfile:
        return DefaultConsumerLagProfile(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            watermark=self.watermark,
            rate=self.rate,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_consumer_lag_profile(code: str, name: str) -> DefaultConsumerLagProfile:
    """Starts a default consumer lag profile in status requested."""
    return DefaultConsumerLagProfile(
        code=code,
        name=name,
        pinned=False,
        watermark=0,
        rate=0.0,
        attempts=0,
        status=DefaultConsumerLagProfileStatus.REQUESTED,
    )


class DefaultConsumerLagProfileRule(Protocol):
    """A rule a default consumer lag profile must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsumerLagProfile) -> list[str]: ...


@dataclass
class DefaultConsumerLagProfileRequiredCodeRule:
    message: str

    def check(self, item: DefaultConsumerLagProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsumerLagProfilePinnedGuardRule:
    limit: int

    def check(self, item: DefaultConsumerLagProfile) -> list[str]:
        if item.pinned and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultConsumerLagProfileAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultConsumerLagProfile) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConsumerLagProfileWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: DefaultConsumerLagProfile) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConsumerLagProfileValidator:
    """Runs every rule of a default consumer lag profile."""

    rules: list[DefaultConsumerLagProfileRule]

    def validate(self, item: DefaultConsumerLagProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultConsumerLagProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsumerLagProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consumer_lag_profile_validator() -> DefaultConsumerLagProfileValidator:
    return DefaultConsumerLagProfileValidator(
        rules=[DefaultConsumerLagProfileRequiredCodeRule(message="default consumer lag profile needs a value"), DefaultConsumerLagProfilePinnedGuardRule(limit=86400), DefaultConsumerLagProfileAttemptsRangeRule(min=16, max=16), DefaultConsumerLagProfileWatermarkRangeRule(min=80, max=3600)],
    )


@dataclass
class DefaultConsumerLagProfileView:
    """How screens and exports show a default consumer lag profile."""

    code: str
    name: str
    pinned_text: str
    watermark: str
    rate: str
    attempts: str
    status_label: str


def to_default_consumer_lag_profile_view(item: DefaultConsumerLagProfile) -> DefaultConsumerLagProfileView:
    return DefaultConsumerLagProfileView(
        code=item.code,
        name=item.name,
        pinned_text=f"{item.pinned}",
        watermark=str(item.watermark),
        rate=format(item.rate, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_default_consumer_lag_profile_views(
    items: list[DefaultConsumerLagProfile],
) -> list[DefaultConsumerLagProfileView]:
    views: list[DefaultConsumerLagProfileView] = []
    for item in items:
        views.append(to_default_consumer_lag_profile_view(item))
    return views


def sum_default_consumer_lag_profile_view(view: DefaultConsumerLagProfileView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_rate = float(view.rate)
    parsed_attempts = int(view.attempts)
    return float(parsed_watermark) + parsed_rate + float(parsed_attempts)


def normalize_default_consumer_lag_profile_code(code: str) -> str:
    """Puts a default consumer lag profile code in its canonical DCLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCLP-"):
        return clean
    return f"DCLP-{clean.replace(' ', '-')}"


def default_consumer_lag_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82666.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82666.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_default_consumer_lag_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_consumer_lag_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-consumer-lag-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
