"""Lenient rule set exceptions: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.review.regional_expectation_score import (
    regional_expectation_score_bucket,
)
from acme_data.domains.quality.expectation.review.tiered_expectation_window import TieredExpectationWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRuleSetExceptionStatus(StrEnum):
    """Where a lenient rule set exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientRuleSetException:
    """A lenient rule set exception. Its code is unique within a tenant."""

    code: str
    label: str
    owner_team: str
    name: str
    feature_name: str
    retries: int
    drift: float
    priority: int
    status: LenientRuleSetExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRuleSetExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientRuleSetExceptionStatus) -> bool:
        match self.status:
            case LenientRuleSetExceptionStatus.PROPOSED:
                match next_:
                    case LenientRuleSetExceptionStatus.REJECTED:
                        return True
                return False
            case LenientRuleSetExceptionStatus.APPROVED:
                return next_ == LenientRuleSetExceptionStatus.REJECTED
            case LenientRuleSetExceptionStatus.REJECTED:
                match next_:
                    case LenientRuleSetExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRuleSetExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rule set exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(float(self.retries) * self.drift, 2)

    def copy(self) -> LenientRuleSetException:
        return LenientRuleSetException(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            name=self.name,
            feature_name=self.feature_name,
            retries=self.retries,
            drift=self.drift,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_rule_set_exception(code: str, label: str) -> LenientRuleSetException:
    """Starts a lenient rule set exception in status proposed."""
    return LenientRuleSetException(
        code=code,
        label=label,
        owner_team="",
        name="",
        feature_name="",
        retries=0,
        drift=0.0,
        priority=0,
        status=LenientRuleSetExceptionStatus.PROPOSED,
    )


class LenientRuleSetExceptionRule(Protocol):
    """A rule a lenient rule set exception must pass. Check returns its problems, or none."""

    def check(self, item: LenientRuleSetException) -> list[str]: ...


@dataclass
class LenientRuleSetExceptionDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientRuleSetException) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LenientRuleSetExceptionAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: LenientRuleSetException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is below minimum"]
        return []


@dataclass
class LenientRuleSetExceptionRequiredNameRule:
    message: str

    def check(self, item: LenientRuleSetException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetExceptionCodeLengthRule:
    max_length: int

    def check(self, item: LenientRuleSetException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRuleSetExceptionPriorityRangeRule:
    min: int
    max: int

    def check(self, item: LenientRuleSetException) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRuleSetExceptionRequiredOwnerTeamRule:
    message: str

    def check(self, item: LenientRuleSetException) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetExceptionValidator:
    """Runs every rule of a lenient rule set exception."""

    rules: list[LenientRuleSetExceptionRule]

    def validate(self, item: LenientRuleSetException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRuleSetException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRuleSetException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rule_set_exception_validator() -> LenientRuleSetExceptionValidator:
    return LenientRuleSetExceptionValidator(
        rules=[LenientRuleSetExceptionDriftRangeRule(min=6.4, max=1898.5), LenientRuleSetExceptionAllowedOwnerTeamRule(allowed=[]), LenientRuleSetExceptionRequiredNameRule(message="lenient rule set exception needs a value"), LenientRuleSetExceptionCodeLengthRule(max_length=64), LenientRuleSetExceptionPriorityRangeRule(min=32, max=86400), LenientRuleSetExceptionRequiredOwnerTeamRule(message="lenient rule set exception needs a value")],
    )


@dataclass
class LenientRuleSetExceptionReport:
    """Totals of lenient rule set exceptions by owner team."""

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


def build_lenient_rule_set_exception_report(
    title: str,
    items: list[LenientRuleSetException],
    clock: Clock,
) -> LenientRuleSetExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientRuleSetExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_rule_set_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def lenient_rule_set_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_lenient_rule_set_exception_code(code: str) -> str:
    """Puts a lenient rule set exception code in its canonical LRSE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRSE-"):
        return clean
    return f"LRSE-{clean.replace(' ', '-')}"


def summarize_tiered_expectation_windows_for_exception(items: list[TieredExpectationWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_rule_set_exceptions_from_window(
    items: list[TieredExpectationWindow],
) -> list[LenientRuleSetException]:
    out: list[LenientRuleSetException] = []
    for item in items:
        derived = new_lenient_rule_set_exception(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_lenient_rule_set_exception(item: LenientRuleSetException) -> str:
    return regional_expectation_score_bucket(item.projected_total())
