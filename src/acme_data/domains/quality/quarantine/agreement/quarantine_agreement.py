"""Quarantine agreements: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.variance.incident_digest import (
    IncidentDigest,
    normalize_incident_digest_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineAgreementStatus(StrEnum):
    """Where a quarantine agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineAgreement:
    """The record of a quarantine agreement and its current status."""

    code: str
    label: str
    owner_id: str
    channel: str
    grace_days: int
    batch_size: int
    timezone: str
    maximum: float
    budget: float
    status: QuarantineAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineAgreementStatus) -> bool:
        match self.status:
            case QuarantineAgreementStatus.PLANNED:
                return next_ == QuarantineAgreementStatus.SCHEDULED or next_ == QuarantineAgreementStatus.IN_PROGRESS
            case QuarantineAgreementStatus.SCHEDULED:
                match next_:
                    case QuarantineAgreementStatus.CANCELLED:
                        return True
                return False
            case QuarantineAgreementStatus.IN_PROGRESS:
                return next_ == QuarantineAgreementStatus.COMPLETED or next_ == QuarantineAgreementStatus.CANCELLED
            case QuarantineAgreementStatus.COMPLETED:
                match next_:
                    case QuarantineAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.maximum - float(self.grace_days), 2)

    def copy(self) -> QuarantineAgreement:
        return QuarantineAgreement(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            channel=self.channel,
            grace_days=self.grace_days,
            batch_size=self.batch_size,
            timezone=self.timezone,
            maximum=self.maximum,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_quarantine_agreement(code: str, label: str) -> QuarantineAgreement:
    """Starts a quarantine agreement in status planned."""
    return QuarantineAgreement(
        code=code,
        label=label,
        owner_id="",
        channel="",
        grace_days=0,
        batch_size=0,
        timezone="",
        maximum=0.0,
        budget=0.0,
        status=QuarantineAgreementStatus.PLANNED,
    )


class QuarantineAgreementRule(Protocol):
    """A rule a quarantine agreement must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineAgreement) -> list[str]: ...


@dataclass
class QuarantineAgreementMaximumRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineAgreement) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineAgreementCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineAgreementCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineAgreementValidator:
    """Runs every rule of a quarantine agreement."""

    rules: list[QuarantineAgreementRule]

    def validate(self, item: QuarantineAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_agreement_validator() -> QuarantineAgreementValidator:
    return QuarantineAgreementValidator(
        rules=[QuarantineAgreementMaximumRangeRule(min=3.7, max=1155.2), QuarantineAgreementCodePrefixRule(prefix="ACM"), QuarantineAgreementCodeLengthRule(max_length=32)],
    )


@dataclass
class QuarantineAgreementView:
    """How screens and exports show a quarantine agreement."""

    code_text: str
    label_text: str
    owner_id: str
    channel_text: str
    grace_days: str
    batch_size: str
    timezone_text: str
    maximum: str
    budget: str
    status_label: str


def to_quarantine_agreement_view(item: QuarantineAgreement) -> QuarantineAgreementView:
    return QuarantineAgreementView(
        code_text=item.code,
        label_text=item.label,
        owner_id=truncate(item.owner_id, 120),
        channel_text=truncate(item.channel, 40),
        grace_days=str(item.grace_days),
        batch_size=str(item.batch_size),
        timezone_text=item.timezone,
        maximum=format(item.maximum, ".2f"),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_agreement_views(items: list[QuarantineAgreement]) -> list[QuarantineAgreementView]:
    views: list[QuarantineAgreementView] = []
    for item in items:
        views.append(to_quarantine_agreement_view(item))
    return views


def sum_quarantine_agreement_view(view: QuarantineAgreementView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_batch_size = int(view.batch_size)
    parsed_maximum = float(view.maximum)
    return float(parsed_grace_days) + float(parsed_batch_size) + parsed_maximum


@dataclass
class QuarantineAgreementReport:
    """Totals of quarantine agreements by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_quarantine_agreement_report(
    title: str,
    items: list[QuarantineAgreement],
    clock: Clock,
) -> QuarantineAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def quarantine_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_quarantine_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_quarantine_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_incident_digests_for_agreement(items: list[IncidentDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_quarantine_agreements_from_digest(items: list[IncidentDigest]) -> list[QuarantineAgreement]:
    out: list[QuarantineAgreement] = []
    for item in items:
        derived = new_quarantine_agreement(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_quarantine_agreement(item: QuarantineAgreement) -> str:
    return normalize_incident_digest_code(item.code)
