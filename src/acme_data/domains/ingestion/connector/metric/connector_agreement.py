"""Connector agreements: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorAgreementStatus(StrEnum):
    """Where a connector agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConnectorAgreement:
    """One connector agreement, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    capacity: int
    job_id: str
    bytes_scanned: int
    row_count: int
    margin: float
    minimum: float
    checksum: str
    status: ConnectorAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConnectorAgreementStatus) -> bool:
        match self.status:
            case ConnectorAgreementStatus.DRAFT:
                return next_ == ConnectorAgreementStatus.PENDING or next_ == ConnectorAgreementStatus.SUSPENDED
            case ConnectorAgreementStatus.PENDING:
                match next_:
                    case ConnectorAgreementStatus.ACTIVE | ConnectorAgreementStatus.SUSPENDED:
                        return True
                return False
            case ConnectorAgreementStatus.ACTIVE:
                return next_ == ConnectorAgreementStatus.SUSPENDED or next_ == ConnectorAgreementStatus.CLOSED
            case ConnectorAgreementStatus.SUSPENDED:
                return next_ == ConnectorAgreementStatus.CLOSED
        return False

    def move_to(self, next_: ConnectorAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(self.minimum - float(self.capacity), 2)

    def copy(self) -> ConnectorAgreement:
        return ConnectorAgreement(
            code=self.code,
            label=self.label,
            budget=self.budget,
            capacity=self.capacity,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            row_count=self.row_count,
            margin=self.margin,
            minimum=self.minimum,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_connector_agreement(code: str, label: str) -> ConnectorAgreement:
    """Starts a connector agreement in status draft."""
    return ConnectorAgreement(
        code=code,
        label=label,
        budget=0.0,
        capacity=0,
        job_id="",
        bytes_scanned=0,
        row_count=0,
        margin=0.0,
        minimum=0.0,
        checksum="",
        status=ConnectorAgreementStatus.DRAFT,
    )


class ConnectorAgreementRule(Protocol):
    """A rule a connector agreement must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorAgreement) -> list[str]: ...


@dataclass
class ConnectorAgreementCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorAgreement) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorAgreementRequiredLabelRule:
    message: str

    def check(self, item: ConnectorAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorAgreementRequiredChecksumRule:
    message: str

    def check(self, item: ConnectorAgreement) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorAgreementValidator:
    """Runs every rule of a connector agreement."""

    rules: list[ConnectorAgreementRule]

    def validate(self, item: ConnectorAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_agreement_validator() -> ConnectorAgreementValidator:
    return ConnectorAgreementValidator(
        rules=[ConnectorAgreementCapacityRangeRule(min=16, max=80), ConnectorAgreementRequiredLabelRule(message="connector agreement needs this field"), ConnectorAgreementRequiredChecksumRule(message="connector agreement needs this field")],
    )


@dataclass
class ConnectorAgreementReport:
    """Totals of connector agreements by label."""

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


def build_connector_agreement_report(
    title: str,
    items: list[ConnectorAgreement],
    clock: Clock,
) -> ConnectorAgreementReport:
    groups: dict[str, list[ConnectorAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return ConnectorAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def connector_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_connector_agreement(score: float) -> str:
    """Names the band a connector agreement score falls in."""
    if score < 14.2:
        return "medium"
    if score < 22.9:
        return "watch"
    return "ok"
