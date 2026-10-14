"""Lenient topic variances: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientTopicVarianceStatus(StrEnum):
    """Where a lenient topic variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientTopicVariance:
    """A lenient topic variance. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    timezone: str
    approved: bool
    visible: bool
    expires_at: int
    amount: float
    pinned: bool
    status: LenientTopicVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTopicVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientTopicVarianceStatus) -> bool:
        match self.status:
            case LenientTopicVarianceStatus.DRAFT:
                return next_ == LenientTopicVarianceStatus.ACTIVE
            case LenientTopicVarianceStatus.PENDING:
                return next_ == LenientTopicVarianceStatus.ACTIVE or next_ == LenientTopicVarianceStatus.CLOSED
            case LenientTopicVarianceStatus.ACTIVE:
                return next_ == LenientTopicVarianceStatus.SUSPENDED or next_ == LenientTopicVarianceStatus.CLOSED
            case LenientTopicVarianceStatus.SUSPENDED:
                match next_:
                    case LenientTopicVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTopicVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient topic variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient topic variance'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.expires_at) + self.amount, 2)

    def copy(self) -> LenientTopicVariance:
        return LenientTopicVariance(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            timezone=self.timezone,
            approved=self.approved,
            visible=self.visible,
            expires_at=self.expires_at,
            amount=self.amount,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_topic_variance(code: str, name: str) -> LenientTopicVariance:
    """Starts a lenient topic variance in status draft."""
    return LenientTopicVariance(
        code=code,
        name=name,
        owner_team="",
        timezone="",
        approved=False,
        visible=False,
        expires_at=0,
        amount=0.0,
        pinned=False,
        status=LenientTopicVarianceStatus.DRAFT,
    )


class LenientTopicVarianceRule(Protocol):
    """A rule a lenient topic variance must pass. Check returns its problems, or none."""

    def check(self, item: LenientTopicVariance) -> list[str]: ...


@dataclass
class LenientTopicVarianceRequiredNameRule:
    message: str

    def check(self, item: LenientTopicVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicVarianceCodeLengthRule:
    max_length: int

    def check(self, item: LenientTopicVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicVarianceRequiredOwnerTeamRule:
    message: str

    def check(self, item: LenientTopicVariance) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicVarianceAmountRangeRule:
    min: float
    max: float

    def check(self, item: LenientTopicVariance) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientTopicVarianceTimezoneLengthRule:
    max_length: int

    def check(self, item: LenientTopicVariance) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicVarianceCodePrefixRule:
    prefix: str

    def check(self, item: LenientTopicVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTopicVarianceValidator:
    """Runs every rule of a lenient topic variance."""

    rules: list[LenientTopicVarianceRule]

    def validate(self, item: LenientTopicVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientTopicVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTopicVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_topic_variance_validator() -> LenientTopicVarianceValidator:
    return LenientTopicVarianceValidator(
        rules=[LenientTopicVarianceRequiredNameRule(message="lenient topic variance needs an entry"), LenientTopicVarianceCodeLengthRule(max_length=86400), LenientTopicVarianceRequiredOwnerTeamRule(message="lenient topic variance needs this field"), LenientTopicVarianceAmountRangeRule(min=0.6, max=3735.0), LenientTopicVarianceTimezoneLengthRule(max_length=86400), LenientTopicVarianceCodePrefixRule(prefix="OPS")],
    )


@dataclass
class LenientTopicVarianceReport:
    """Totals of lenient topic variances by owner team."""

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


def build_lenient_topic_variance_report(
    title: str,
    items: list[LenientTopicVariance],
    clock: Clock,
) -> LenientTopicVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientTopicVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_topic_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48063.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_topic_variance(score: float) -> str:
    """Names the band a lenient topic variance score falls in."""
    if score < 45.2:
        return "watch"
    if score < 80.8:
        return "elevated"
    if score < 87.3:
        return "high"
    return "medium"
