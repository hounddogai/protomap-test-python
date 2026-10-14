"""Capped check run rules: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCheckRunRuleStatus(StrEnum):
    """Where a capped check run rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedCheckRunRule:
    """The record of a capped check run rule and its current status."""

    code: str
    name: str
    score: float
    attempts: int
    label: str
    phone: str
    status: CappedCheckRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCheckRunRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedCheckRunRuleStatus) -> bool:
        match self.status:
            case CappedCheckRunRuleStatus.REQUESTED:
                return next_ == CappedCheckRunRuleStatus.GRANTED
            case CappedCheckRunRuleStatus.GRANTED:
                return next_ == CappedCheckRunRuleStatus.REVOKED or next_ == CappedCheckRunRuleStatus.EXPIRED
            case CappedCheckRunRuleStatus.REVOKED:
                match next_:
                    case CappedCheckRunRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCheckRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped check run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(self.score * float(self.attempts), 2)

    def copy(self) -> CappedCheckRunRule:
        return CappedCheckRunRule(
            code=self.code,
            name=self.name,
            score=self.score,
            attempts=self.attempts,
            label=self.label,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_check_run_rule(code: str, name: str) -> CappedCheckRunRule:
    """Starts a capped check run rule in status requested."""
    return CappedCheckRunRule(
        code=code,
        name=name,
        score=0.0,
        attempts=0,
        label="",
        phone="",
        status=CappedCheckRunRuleStatus.REQUESTED,
    )


class CappedCheckRunRuleRule(Protocol):
    """A rule a capped check run rule must pass. Check returns its problems, or none."""

    def check(self, item: CappedCheckRunRule) -> list[str]: ...


@dataclass
class CappedCheckRunRuleRequiredNameRule:
    message: str

    def check(self, item: CappedCheckRunRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCheckRunRulePhoneLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunRule) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunRuleLabelLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunRuleValidator:
    """Runs every rule of a capped check run rule."""

    rules: list[CappedCheckRunRuleRule]

    def validate(self, item: CappedCheckRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCheckRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCheckRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_check_run_rule_validator() -> CappedCheckRunRuleValidator:
    return CappedCheckRunRuleValidator(
        rules=[CappedCheckRunRuleRequiredNameRule(message="capped check run rule needs this field"), CappedCheckRunRulePhoneLengthRule(max_length=1000), CappedCheckRunRuleLabelLengthRule(max_length=1000)],
    )


@dataclass
class CappedCheckRunRuleView:
    """How screens and exports show a capped check run rule."""

    code: str
    name: str
    score_text: str
    attempts: str
    label: str
    phone: str
    status_label: str


def to_capped_check_run_rule_view(item: CappedCheckRunRule) -> CappedCheckRunRuleView:
    return CappedCheckRunRuleView(
        code=item.code,
        name=item.name,
        score_text=format(item.score, ".2f"),
        attempts=str(item.attempts),
        label=item.label,
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_capped_check_run_rule_views(items: list[CappedCheckRunRule]) -> list[CappedCheckRunRuleView]:
    views: list[CappedCheckRunRuleView] = []
    for item in items:
        views.append(to_capped_check_run_rule_view(item))
    return views


def sum_capped_check_run_rule_view(view: CappedCheckRunRuleView) -> float:
    parsed_score = float(view.score_text)
    parsed_attempts = int(view.attempts)
    return parsed_score + float(parsed_attempts)


@dataclass
class CappedCheckRunRuleReport:
    """Totals of capped check run rules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_check_run_rule_report(
    title: str,
    items: list[CappedCheckRunRule],
    clock: Clock,
) -> CappedCheckRunRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedCheckRunRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_check_run_rule(score: float) -> str:
    """Names the band a capped check run rule score falls in."""
    if score < 12.0:
        return "elevated"
    if score < 77.0:
        return "watch"
    if score < 96.7:
        return "critical"
    return "high"


def capped_check_run_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42171.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42171.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_capped_check_run_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
