"""Pending purpose agreements: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingPurposeAgreementStatus(StrEnum):
    """Where a pending purpose agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingPurposeAgreement:
    """A pending purpose agreement. Its code is unique within a tenant."""

    code: str
    label: str
    revision: int
    country: str
    visible: bool
    status: PendingPurposeAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPurposeAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingPurposeAgreementStatus) -> bool:
        match self.status:
            case PendingPurposeAgreementStatus.IDLE:
                return next_ == PendingPurposeAgreementStatus.WARMING
            case PendingPurposeAgreementStatus.WARMING:
                match next_:
                    case PendingPurposeAgreementStatus.DRAINING:
                        return True
                return False
            case PendingPurposeAgreementStatus.READY:
                return next_ == PendingPurposeAgreementStatus.DRAINING or next_ == PendingPurposeAgreementStatus.STOPPED
            case PendingPurposeAgreementStatus.DRAINING:
                return next_ == PendingPurposeAgreementStatus.STOPPED
        return False

    def move_to(self, next_: PendingPurposeAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending purpose agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> PendingPurposeAgreement:
        return PendingPurposeAgreement(
            code=self.code,
            label=self.label,
            revision=self.revision,
            country=self.country,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_purpose_agreement(code: str, label: str) -> PendingPurposeAgreement:
    """Starts a pending purpose agreement in status idle."""
    return PendingPurposeAgreement(
        code=code,
        label=label,
        revision=0,
        country="",
        visible=False,
        status=PendingPurposeAgreementStatus.IDLE,
    )


class PendingPurposeAgreementRule(Protocol):
    """A rule a pending purpose agreement must pass. Check returns its problems, or none."""

    def check(self, item: PendingPurposeAgreement) -> list[str]: ...


@dataclass
class PendingPurposeAgreementRequiredCountryRule:
    message: str

    def check(self, item: PendingPurposeAgreement) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingPurposeAgreementRequiredCodeRule:
    message: str

    def check(self, item: PendingPurposeAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingPurposeAgreementRequiredLabelRule:
    message: str

    def check(self, item: PendingPurposeAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingPurposeAgreementLabelLengthRule:
    max_length: int

    def check(self, item: PendingPurposeAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPurposeAgreementRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PendingPurposeAgreement) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class PendingPurposeAgreementValidator:
    """Runs every rule of a pending purpose agreement."""

    rules: list[PendingPurposeAgreementRule]

    def validate(self, item: PendingPurposeAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingPurposeAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingPurposeAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_purpose_agreement_validator() -> PendingPurposeAgreementValidator:
    return PendingPurposeAgreementValidator(
        rules=[PendingPurposeAgreementRequiredCountryRule(message="pending purpose agreement needs an entry"), PendingPurposeAgreementRequiredCodeRule(message="pending purpose agreement needs a value"), PendingPurposeAgreementRequiredLabelRule(message="pending purpose agreement needs this field"), PendingPurposeAgreementLabelLengthRule(max_length=16), PendingPurposeAgreementRevisionRangeRule(min=120, max=120)],
    )


@dataclass
class PendingPurposeAgreementView:
    """How screens and exports show a pending purpose agreement."""

    code: str
    label: str
    revision: str
    country_text: str
    visible_text: str
    status_label: str


def to_pending_purpose_agreement_view(item: PendingPurposeAgreement) -> PendingPurposeAgreementView:
    return PendingPurposeAgreementView(
        code=item.code,
        label=item.label,
        revision=str(item.revision),
        country_text=item.country,
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_pending_purpose_agreement_views(items: list[PendingPurposeAgreement]) -> list[PendingPurposeAgreementView]:
    views: list[PendingPurposeAgreementView] = []
    for item in items:
        views.append(to_pending_purpose_agreement_view(item))
    return views


def sum_pending_purpose_agreement_view(view: PendingPurposeAgreementView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class PendingPurposeAgreementReport:
    """Totals of pending purpose agreements by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_pending_purpose_agreement_report(
    title: str,
    items: list[PendingPurposeAgreement],
    clock: Clock,
) -> PendingPurposeAgreementReport:
    groups: dict[str, list[PendingPurposeAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingPurposeAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingPurposeAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_purpose_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_purpose_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def pending_purpose_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def pending_purpose_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3978.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3978.0:
            break
        spent += amount
        accepted += 1
    return accepted
