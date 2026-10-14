"""Seasonal replay summaries: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.rolling_lag_profile.weighted_consumer_lag_profile import (
    WeightedConsumerLagProfile,
    weighted_consumer_lag_profile_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalReplaySummaryStatus(StrEnum):
    """Where a seasonal replay summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalReplaySummary:
    """A seasonal replay summary as the replay team keeps it."""

    code: str
    title: str
    contact_email: str
    starts_at: int
    checksum: str
    summary: str
    weight: float
    status: SeasonalReplaySummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalReplaySummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalReplaySummaryStatus) -> bool:
        match self.status:
            case SeasonalReplaySummaryStatus.PROPOSED:
                match next_:
                    case SeasonalReplaySummaryStatus.REJECTED:
                        return True
                return False
            case SeasonalReplaySummaryStatus.APPROVED:
                return next_ == SeasonalReplaySummaryStatus.WITHDRAWN
            case SeasonalReplaySummaryStatus.REJECTED:
                match next_:
                    case SeasonalReplaySummaryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalReplaySummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal replay summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(float(self.starts_at) - self.weight, 2)

    def copy(self) -> SeasonalReplaySummary:
        return SeasonalReplaySummary(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            starts_at=self.starts_at,
            checksum=self.checksum,
            summary=self.summary,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_replay_summary(code: str, title: str) -> SeasonalReplaySummary:
    """Starts a seasonal replay summary in status proposed."""
    return SeasonalReplaySummary(
        code=code,
        title=title,
        contact_email="",
        starts_at=0,
        checksum="",
        summary="",
        weight=0.0,
        status=SeasonalReplaySummaryStatus.PROPOSED,
    )


class SeasonalReplaySummaryRule(Protocol):
    """A rule a seasonal replay summary must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalReplaySummary) -> list[str]: ...


@dataclass
class SeasonalReplaySummaryWeightRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalReplaySummary) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalReplaySummaryCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalReplaySummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalReplaySummaryChecksumLengthRule:
    max_length: int

    def check(self, item: SeasonalReplaySummary) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalReplaySummaryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalReplaySummary) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalReplaySummaryRequiredTitleRule:
    message: str

    def check(self, item: SeasonalReplaySummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalReplaySummaryRequiredChecksumRule:
    message: str

    def check(self, item: SeasonalReplaySummary) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalReplaySummaryValidator:
    """Runs every rule of a seasonal replay summary."""

    rules: list[SeasonalReplaySummaryRule]

    def validate(self, item: SeasonalReplaySummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalReplaySummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalReplaySummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_replay_summary_validator() -> SeasonalReplaySummaryValidator:
    return SeasonalReplaySummaryValidator(
        rules=[SeasonalReplaySummaryWeightRangeRule(min=7.9, max=3905.9), SeasonalReplaySummaryCodePrefixRule(prefix="OPS"), SeasonalReplaySummaryChecksumLengthRule(max_length=86400), SeasonalReplaySummaryStartsAtRangeRule(min=64, max=120), SeasonalReplaySummaryRequiredTitleRule(message="seasonal replay summary needs this field"), SeasonalReplaySummaryRequiredChecksumRule(message="seasonal replay summary needs an entry")],
    )


def merge_seasonal_replay_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_replay_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-replay-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_replay_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7547.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7547.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_consumer_lag_profiles_for_summary(
    items: list[WeightedConsumerLagProfile],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_seasonal_replay_summaries_from_profile(
    items: list[WeightedConsumerLagProfile],
) -> list[SeasonalReplaySummary]:
    out: list[SeasonalReplaySummary] = []
    for item in items:
        derived = new_seasonal_replay_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_seasonal_replay_summary(item: SeasonalReplaySummary) -> str:
    return weighted_consumer_lag_profile_bucket(item.weighted_total())
