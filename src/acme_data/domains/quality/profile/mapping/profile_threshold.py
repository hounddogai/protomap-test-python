"""Profile thresholds: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileThresholdStatus(StrEnum):
    """Where a profile threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ProfileThreshold:
    """One profile threshold, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    feature_name: str
    notes: str
    cost: float
    starts_at: int
    rate: float
    status: ProfileThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ProfileThresholdStatus) -> bool:
        match self.status:
            case ProfileThresholdStatus.DRAFT:
                match next_:
                    case ProfileThresholdStatus.ACTIVE | ProfileThresholdStatus.SUSPENDED:
                        return True
                return False
            case ProfileThresholdStatus.PENDING:
                match next_:
                    case ProfileThresholdStatus.CLOSED:
                        return True
                return False
            case ProfileThresholdStatus.ACTIVE:
                return next_ == ProfileThresholdStatus.SUSPENDED or next_ == ProfileThresholdStatus.CLOSED
            case ProfileThresholdStatus.SUSPENDED:
                return next_ == ProfileThresholdStatus.CLOSED
        return False

    def move_to(self, next_: ProfileThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'profile threshold'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.starts_at) * self.rate, 2)

    def copy(self) -> ProfileThreshold:
        return ProfileThreshold(
            code=self.code,
            title=self.title,
            revision=self.revision,
            feature_name=self.feature_name,
            notes=self.notes,
            cost=self.cost,
            starts_at=self.starts_at,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_threshold(code: str, title: str) -> ProfileThreshold:
    """Starts a profile threshold in status draft."""
    return ProfileThreshold(
        code=code,
        title=title,
        revision=0,
        feature_name="",
        notes="",
        cost=0.0,
        starts_at=0,
        rate=0.0,
        status=ProfileThresholdStatus.DRAFT,
    )


class ProfileThresholdRule(Protocol):
    """A rule a profile threshold must pass. Check returns its problems, or none."""

    def check(self, item: ProfileThreshold) -> list[str]: ...


@dataclass
class ProfileThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ProfileThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileThresholdCostRangeRule:
    min: float
    max: float

    def check(self, item: ProfileThreshold) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ProfileThresholdRequiredFeatureNameRule:
    message: str

    def check(self, item: ProfileThreshold) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileThresholdStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ProfileThreshold) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileThresholdRequiredTitleRule:
    message: str

    def check(self, item: ProfileThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileThresholdAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ProfileThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is below minimum"]
        return []


@dataclass
class ProfileThresholdValidator:
    """Runs every rule of a profile threshold."""

    rules: list[ProfileThresholdRule]

    def validate(self, item: ProfileThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_threshold_validator() -> ProfileThresholdValidator:
    return ProfileThresholdValidator(
        rules=[ProfileThresholdCodePrefixRule(prefix="REF"), ProfileThresholdCostRangeRule(min=3.4, max=4029.1), ProfileThresholdRequiredFeatureNameRule(message="profile threshold needs an entry"), ProfileThresholdStartsAtRangeRule(min=32, max=3600), ProfileThresholdRequiredTitleRule(message="profile threshold needs an entry"), ProfileThresholdAllowedNotesRule(allowed=[])],
    )


@dataclass
class ProfileThresholdReport:
    """Totals of profile thresholds by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_profile_threshold_report(
    title: str,
    items: list[ProfileThreshold],
    clock: Clock,
) -> ProfileThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ProfileThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_profile_threshold_code(code: str) -> str:
    """Puts a profile threshold code in its canonical PT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PT-"):
        return clean
    return f"PT-{clean.replace(' ', '-')}"


def profile_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9480.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9480.0:
            break
        spent += amount
        accepted += 1
    return accepted


def profile_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_profile_threshold(score: float) -> str:
    """Names the band a profile threshold score falls in."""
    if score < 34.6:
        return "low"
    if score < 88.9:
        return "minimal"
    if score < 95.7:
        return "ok"
    return "medium"
