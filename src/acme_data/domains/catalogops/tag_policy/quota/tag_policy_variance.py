"""Tag policy variances: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TagPolicyVarianceStatus(StrEnum):
    """Where a tag policy variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TagPolicyVariance:
    """One tag policy variance, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    priority: int
    model_id: str
    score: float
    approved: bool
    budget: float
    minimum: float
    status: TagPolicyVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyVarianceStatus) -> bool:
        match self.status:
            case TagPolicyVarianceStatus.REQUESTED:
                match next_:
                    case TagPolicyVarianceStatus.EXPIRED:
                        return True
                return False
            case TagPolicyVarianceStatus.GRANTED:
                match next_:
                    case TagPolicyVarianceStatus.REVOKED | TagPolicyVarianceStatus.EXPIRED:
                        return True
                return False
            case TagPolicyVarianceStatus.REVOKED:
                match next_:
                    case TagPolicyVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(self.minimum + self.score, 2)

    def copy(self) -> TagPolicyVariance:
        return TagPolicyVariance(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            priority=self.priority,
            model_id=self.model_id,
            score=self.score,
            approved=self.approved,
            budget=self.budget,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_variance(code: str, label: str) -> TagPolicyVariance:
    """Starts a tag policy variance in status requested."""
    return TagPolicyVariance(
        code=code,
        label=label,
        bytes_scanned=0,
        priority=0,
        model_id="",
        score=0.0,
        approved=False,
        budget=0.0,
        minimum=0.0,
        status=TagPolicyVarianceStatus.REQUESTED,
    )


class TagPolicyVarianceRule(Protocol):
    """A rule a tag policy variance must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyVariance) -> list[str]: ...


@dataclass
class TagPolicyVarianceAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TagPolicyVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class TagPolicyVarianceModelIdLengthRule:
    max_length: int

    def check(self, item: TagPolicyVariance) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyVarianceLabelLengthRule:
    max_length: int

    def check(self, item: TagPolicyVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyVarianceValidator:
    """Runs every rule of a tag policy variance."""

    rules: list[TagPolicyVarianceRule]

    def validate(self, item: TagPolicyVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_variance_validator() -> TagPolicyVarianceValidator:
    return TagPolicyVarianceValidator(
        rules=[TagPolicyVarianceAllowedLabelRule(allowed=[]), TagPolicyVarianceModelIdLengthRule(max_length=80), TagPolicyVarianceLabelLengthRule(max_length=120)],
    )


@dataclass
class TagPolicyVarianceView:
    """How screens and exports show a tag policy variance."""

    code: str
    label: str
    bytes_scanned: str
    priority_text: str
    model_id_text: str
    score: str
    approved: str
    budget: str
    minimum: str
    status_label: str


def to_tag_policy_variance_view(item: TagPolicyVariance) -> TagPolicyVarianceView:
    return TagPolicyVarianceView(
        code=item.code,
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        priority_text=str(item.priority),
        model_id_text=item.model_id,
        score=format(item.score, ".2f"),
        approved=f"{item.approved}",
        budget=format(item.budget, ".2f"),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_variance_views(items: list[TagPolicyVariance]) -> list[TagPolicyVarianceView]:
    views: list[TagPolicyVarianceView] = []
    for item in items:
        views.append(to_tag_policy_variance_view(item))
    return views


def sum_tag_policy_variance_view(view: TagPolicyVarianceView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_priority = int(view.priority_text)
    parsed_score = float(view.score)
    return float(parsed_bytes_scanned) + float(parsed_priority) + parsed_score


@dataclass
class TagPolicyVarianceReport:
    """Totals of tag policy variances by label."""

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


def build_tag_policy_variance_report(
    title: str,
    items: list[TagPolicyVariance],
    clock: Clock,
) -> TagPolicyVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicyVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tag_policy_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69744.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69744.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tag_policy_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tag_policy_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
