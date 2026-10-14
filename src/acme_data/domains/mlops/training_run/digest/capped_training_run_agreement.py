"""Capped training run agreements: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedTrainingRunAgreementStatus(StrEnum):
    """Where a capped training run agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedTrainingRunAgreement:
    """A capped training run agreement. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    label: str
    sequence: int
    description: str
    tags: list[str]
    channel: str
    expires_at: int
    maximum: float
    approved: bool
    status: CappedTrainingRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTrainingRunAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedTrainingRunAgreementStatus) -> bool:
        match self.status:
            case CappedTrainingRunAgreementStatus.OPEN:
                match next_:
                    case CappedTrainingRunAgreementStatus.RESOLVED | CappedTrainingRunAgreementStatus.REOPENED:
                        return True
                return False
            case CappedTrainingRunAgreementStatus.IN_REVIEW:
                match next_:
                    case CappedTrainingRunAgreementStatus.RESOLVED:
                        return True
                return False
            case CappedTrainingRunAgreementStatus.RESOLVED:
                match next_:
                    case CappedTrainingRunAgreementStatus.REOPENED:
                        return True
                return False
            case CappedTrainingRunAgreementStatus.REOPENED:
                return next_ == CappedTrainingRunAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedTrainingRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped training run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped training run agreement'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.maximum + float(self.expires_at), 2)

    def copy(self) -> CappedTrainingRunAgreement:
        return CappedTrainingRunAgreement(
            code=self.code,
            name=self.name,
            partition=self.partition,
            label=self.label,
            sequence=self.sequence,
            description=self.description,
            tags=self.tags,
            channel=self.channel,
            expires_at=self.expires_at,
            maximum=self.maximum,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_training_run_agreement(code: str, name: str) -> CappedTrainingRunAgreement:
    """Starts a capped training run agreement in status open."""
    return CappedTrainingRunAgreement(
        code=code,
        name=name,
        partition="",
        label="",
        sequence=0,
        description="",
        tags=[],
        channel="",
        expires_at=0,
        maximum=0.0,
        approved=False,
        status=CappedTrainingRunAgreementStatus.OPEN,
    )


@dataclass
class CappedTrainingRunAgreementView:
    """How screens and exports show a capped training run agreement."""

    code: str
    name_text: str
    partition: str
    label: str
    sequence: str
    description: str
    channel: str
    expires_at: str
    maximum: str
    approved: str
    status_label: str


def to_capped_training_run_agreement_view(item: CappedTrainingRunAgreement) -> CappedTrainingRunAgreementView:
    return CappedTrainingRunAgreementView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 40),
        partition=item.partition,
        label=item.label,
        sequence=str(item.sequence),
        description=item.description,
        channel=item.channel,
        expires_at=str(item.expires_at),
        maximum=format(item.maximum, ".2f"),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_training_run_agreement_views(
    items: list[CappedTrainingRunAgreement],
) -> list[CappedTrainingRunAgreementView]:
    views: list[CappedTrainingRunAgreementView] = []
    for item in items:
        views.append(to_capped_training_run_agreement_view(item))
    return views


def sum_capped_training_run_agreement_view(view: CappedTrainingRunAgreementView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_expires_at = int(view.expires_at)
    parsed_maximum = float(view.maximum)
    return float(parsed_sequence) + float(parsed_expires_at) + parsed_maximum


@dataclass
class CappedTrainingRunAgreementReport:
    """Totals of capped training run agreements by channel."""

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


def build_capped_training_run_agreement_report(
    title: str,
    items: list[CappedTrainingRunAgreement],
    clock: Clock,
) -> CappedTrainingRunAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedTrainingRunAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_capped_training_run_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-training-run-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_training_run_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_capped_training_run_agreement_code(code: str) -> str:
    """Puts a capped training run agreement code in its canonical CTRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CTRA-"):
        return clean
    return f"CTRA-{clean.replace(' ', '-')}"


def capped_training_run_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
