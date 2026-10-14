"""Regional quarantine variances: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalQuarantineVarianceStatus(StrEnum):
    """Where a regional quarantine variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalQuarantineVariance:
    """A regional quarantine variance as the quarantine team keeps it."""

    code: str
    name: str
    partition: str
    amount: float
    approved: bool
    freshness_hours: int
    status: RegionalQuarantineVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQuarantineVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalQuarantineVarianceStatus) -> bool:
        match self.status:
            case RegionalQuarantineVarianceStatus.REQUESTED:
                return next_ == RegionalQuarantineVarianceStatus.REVOKED
            case RegionalQuarantineVarianceStatus.GRANTED:
                match next_:
                    case RegionalQuarantineVarianceStatus.REVOKED | RegionalQuarantineVarianceStatus.EXPIRED:
                        return True
                return False
            case RegionalQuarantineVarianceStatus.REVOKED:
                match next_:
                    case RegionalQuarantineVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalQuarantineVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional quarantine variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional quarantine variance'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.freshness_hours) + self.amount, 2)

    def copy(self) -> RegionalQuarantineVariance:
        return RegionalQuarantineVariance(
            code=self.code,
            name=self.name,
            partition=self.partition,
            amount=self.amount,
            approved=self.approved,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_quarantine_variance(code: str, name: str) -> RegionalQuarantineVariance:
    """Starts a regional quarantine variance in status requested."""
    return RegionalQuarantineVariance(
        code=code,
        name=name,
        partition="",
        amount=0.0,
        approved=False,
        freshness_hours=0,
        status=RegionalQuarantineVarianceStatus.REQUESTED,
    )


class RegionalQuarantineVarianceRule(Protocol):
    """A rule a regional quarantine variance must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQuarantineVariance) -> list[str]: ...


@dataclass
class RegionalQuarantineVarianceRequiredPartitionRule:
    message: str

    def check(self, item: RegionalQuarantineVariance) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQuarantineVarianceRequiredCodeRule:
    message: str

    def check(self, item: RegionalQuarantineVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQuarantineVarianceRequiredNameRule:
    message: str

    def check(self, item: RegionalQuarantineVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQuarantineVarianceValidator:
    """Runs every rule of a regional quarantine variance."""

    rules: list[RegionalQuarantineVarianceRule]

    def validate(self, item: RegionalQuarantineVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalQuarantineVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQuarantineVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_quarantine_variance_validator() -> RegionalQuarantineVarianceValidator:
    return RegionalQuarantineVarianceValidator(
        rules=[RegionalQuarantineVarianceRequiredPartitionRule(message="regional quarantine variance needs this field"), RegionalQuarantineVarianceRequiredCodeRule(message="regional quarantine variance needs a value"), RegionalQuarantineVarianceRequiredNameRule(message="regional quarantine variance needs a value")],
    )


@dataclass
class RegionalQuarantineVarianceView:
    """How screens and exports show a regional quarantine variance."""

    code_text: str
    name_text: str
    partition: str
    amount_text: str
    approved: str
    freshness_hours_text: str
    status_label: str


def to_regional_quarantine_variance_view(item: RegionalQuarantineVariance) -> RegionalQuarantineVarianceView:
    return RegionalQuarantineVarianceView(
        code_text=truncate(item.code, 120),
        name_text=item.name,
        partition=item.partition,
        amount_text=format(item.amount, ".2f"),
        approved=f"{item.approved}",
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_regional_quarantine_variance_views(
    items: list[RegionalQuarantineVariance],
) -> list[RegionalQuarantineVarianceView]:
    views: list[RegionalQuarantineVarianceView] = []
    for item in items:
        views.append(to_regional_quarantine_variance_view(item))
    return views


def sum_regional_quarantine_variance_view(view: RegionalQuarantineVarianceView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_amount + float(parsed_freshness_hours)


@dataclass
class RegionalQuarantineVarianceReport:
    """Totals of regional quarantine variances by name."""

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


def build_regional_quarantine_variance_report(
    title: str,
    items: list[RegionalQuarantineVariance],
    clock: Clock,
) -> RegionalQuarantineVarianceReport:
    groups: dict[str, list[RegionalQuarantineVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalQuarantineVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return RegionalQuarantineVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_quarantine_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_quarantine_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
