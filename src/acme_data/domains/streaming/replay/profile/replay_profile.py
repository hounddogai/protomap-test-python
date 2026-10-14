"""Replay profiles: the record, its validation rules, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_digest.fallback_replay_adjustment import FallbackReplayAdjustment
from acme_data.domains.streaming.replay.replay_digest.replay_threshold import replay_threshold_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayProfileStatus(StrEnum):
    """Where a replay profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ReplayProfile:
    """A replay profile. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    owner_team: str
    currency: str
    status: ReplayProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ReplayProfileStatus) -> bool:
        match self.status:
            case ReplayProfileStatus.PLANNED:
                match next_:
                    case ReplayProfileStatus.CANCELLED:
                        return True
                return False
            case ReplayProfileStatus.SCHEDULED:
                match next_:
                    case ReplayProfileStatus.IN_PROGRESS:
                        return True
                return False
            case ReplayProfileStatus.IN_PROGRESS:
                return next_ == ReplayProfileStatus.COMPLETED
            case ReplayProfileStatus.COMPLETED:
                return next_ == ReplayProfileStatus.CANCELLED
        return False

    def move_to(self, next_: ReplayProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'replay profile'} {self.code}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> ReplayProfile:
        return ReplayProfile(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            owner_team=self.owner_team,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_replay_profile(code: str, label: str) -> ReplayProfile:
    """Starts a replay profile in status planned."""
    return ReplayProfile(
        code=code,
        label=label,
        bytes_scanned=0,
        owner_team="",
        currency="",
        status=ReplayProfileStatus.PLANNED,
    )


class ReplayProfileRule(Protocol):
    """A rule a replay profile must pass. Check returns its problems, or none."""

    def check(self, item: ReplayProfile) -> list[str]: ...


@dataclass
class ReplayProfileBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ReplayProfile) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayProfileCodePrefixRule:
    prefix: str

    def check(self, item: ReplayProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplayProfileRequiredOwnerTeamRule:
    message: str

    def check(self, item: ReplayProfile) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayProfileCurrencyLengthRule:
    max_length: int

    def check(self, item: ReplayProfile) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ReplayProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ReplayProfileOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ReplayProfile) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayProfileValidator:
    """Runs every rule of a replay profile."""

    rules: list[ReplayProfileRule]

    def validate(self, item: ReplayProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_profile_validator() -> ReplayProfileValidator:
    return ReplayProfileValidator(
        rules=[ReplayProfileBytesScannedRangeRule(min=32, max=80), ReplayProfileCodePrefixRule(prefix="REF"), ReplayProfileRequiredOwnerTeamRule(message="replay profile needs an entry"), ReplayProfileCurrencyLengthRule(max_length=120), ReplayProfileAllowedCodeRule(allowed=["scheduled", "primary"]), ReplayProfileOwnerTeamLengthRule(max_length=80)],
    )


@dataclass
class ReplayProfileReport:
    """Totals of replay profiles by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_replay_profile_report(title: str, items: list[ReplayProfile], clock: Clock) -> ReplayProfileReport:
    groups: dict[str, list[ReplayProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ReplayProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_replay_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_replay_profile(score: float) -> str:
    """Names the band a replay profile score falls in."""
    if score < 14.5:
        return "elevated"
    if score < 46.9:
        return "medium"
    if score < 79.8:
        return "minimal"
    return "ok"


def merge_replay_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_replay_adjustments_for_profile(items: list[FallbackReplayAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_replay_profiles_from_adjustment(items: list[FallbackReplayAdjustment]) -> list[ReplayProfile]:
    out: list[ReplayProfile] = []
    for item in items:
        derived = new_replay_profile(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_replay_profile(item: ReplayProfile) -> str:
    return replay_threshold_bucket(item.measured_value())
