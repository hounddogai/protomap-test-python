"""Default replay profiles: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultReplayProfileStatus(StrEnum):
    """Where a default replay profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultReplayProfile:
    """The record of a default replay profile and its current status."""

    code: str
    label: str
    checksum: str
    floor_value: float
    title: str
    name: str
    maximum: float
    feature_name: str
    status: DefaultReplayProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultReplayProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultReplayProfileStatus) -> bool:
        match self.status:
            case DefaultReplayProfileStatus.DRAFT:
                match next_:
                    case DefaultReplayProfileStatus.SUSPENDED:
                        return True
                return False
            case DefaultReplayProfileStatus.PENDING:
                match next_:
                    case DefaultReplayProfileStatus.SUSPENDED | DefaultReplayProfileStatus.CLOSED:
                        return True
                return False
            case DefaultReplayProfileStatus.ACTIVE:
                match next_:
                    case DefaultReplayProfileStatus.SUSPENDED:
                        return True
                return False
            case DefaultReplayProfileStatus.SUSPENDED:
                return next_ == DefaultReplayProfileStatus.CLOSED
        return False

    def move_to(self, next_: DefaultReplayProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default replay profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default replay profile'} {self.code}"

    def projected_value(self) -> float:
        return round(self.maximum - self.floor_value, 2)

    def copy(self) -> DefaultReplayProfile:
        return DefaultReplayProfile(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            floor_value=self.floor_value,
            title=self.title,
            name=self.name,
            maximum=self.maximum,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_replay_profile(code: str, label: str) -> DefaultReplayProfile:
    """Starts a default replay profile in status draft."""
    return DefaultReplayProfile(
        code=code,
        label=label,
        checksum="",
        floor_value=0.0,
        title="",
        name="",
        maximum=0.0,
        feature_name="",
        status=DefaultReplayProfileStatus.DRAFT,
    )


class DefaultReplayProfileRule(Protocol):
    """A rule a default replay profile must pass. Check returns its problems, or none."""

    def check(self, item: DefaultReplayProfile) -> list[str]: ...


@dataclass
class DefaultReplayProfileRequiredCodeRule:
    message: str

    def check(self, item: DefaultReplayProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultReplayProfileRequiredLabelRule:
    message: str

    def check(self, item: DefaultReplayProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultReplayProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultReplayProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class DefaultReplayProfileLabelLengthRule:
    max_length: int

    def check(self, item: DefaultReplayProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultReplayProfileTitleLengthRule:
    max_length: int

    def check(self, item: DefaultReplayProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultReplayProfileMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultReplayProfile) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultReplayProfileValidator:
    """Runs every rule of a default replay profile."""

    rules: list[DefaultReplayProfileRule]

    def validate(self, item: DefaultReplayProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultReplayProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultReplayProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_replay_profile_validator() -> DefaultReplayProfileValidator:
    return DefaultReplayProfileValidator(
        rules=[DefaultReplayProfileRequiredCodeRule(message="default replay profile needs an entry"), DefaultReplayProfileRequiredLabelRule(message="default replay profile needs a value"), DefaultReplayProfileAllowedCodeRule(allowed=["default", "global", "seasonal"]), DefaultReplayProfileLabelLengthRule(max_length=80), DefaultReplayProfileTitleLengthRule(max_length=16), DefaultReplayProfileMaximumRangeRule(min=1.4, max=4401.7)],
    )


@dataclass
class DefaultReplayProfileReport:
    """Totals of default replay profiles by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_replay_profile_report(
    title: str,
    items: list[DefaultReplayProfile],
    clock: Clock,
) -> DefaultReplayProfileReport:
    groups: dict[str, list[DefaultReplayProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultReplayProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return DefaultReplayProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_default_replay_profile(score: float) -> str:
    """Names the band a default replay profile score falls in."""
    if score < 38.4:
        return "high"
    if score < 42.3:
        return "watch"
    if score < 63.4:
        return "critical"
    if score < 64.2:
        return "ok"
    return "elevated"


def probe_default_replay_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-replay-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_replay_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88627.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88627.0:
            break
        spent += amount
        accepted += 1
    return accepted
