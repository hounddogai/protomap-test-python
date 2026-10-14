"""Pending training run summaries: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.assignment.batched_evaluation_assignment import BatchedEvaluationAssignment
from acme_data.domains.mlops.evaluation.assignment.evaluation_digest import evaluation_digest_bucket
from acme_data.domains.mlops.training_run.rule.default_training_run_assignment import (
    default_training_run_assignment_bucket,
)
from acme_data.domains.mlops.training_run.rule.lenient_training_run_snapshot import LenientTrainingRunSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingTrainingRunSummaryStatus(StrEnum):
    """Where a pending training run summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingTrainingRunSummary:
    """A pending training run summary. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    channel: str
    owner_team: str
    status: PendingTrainingRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTrainingRunSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingTrainingRunSummaryStatus) -> bool:
        match self.status:
            case PendingTrainingRunSummaryStatus.REQUESTED:
                return next_ == PendingTrainingRunSummaryStatus.REVOKED or next_ == PendingTrainingRunSummaryStatus.EXPIRED
            case PendingTrainingRunSummaryStatus.GRANTED:
                return next_ == PendingTrainingRunSummaryStatus.REVOKED or next_ == PendingTrainingRunSummaryStatus.EXPIRED
            case PendingTrainingRunSummaryStatus.REVOKED:
                return next_ == PendingTrainingRunSummaryStatus.EXPIRED
        return False

    def move_to(self, next_: PendingTrainingRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending training run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> PendingTrainingRunSummary:
        return PendingTrainingRunSummary(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            channel=self.channel,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_training_run_summary(code: str, label: str) -> PendingTrainingRunSummary:
    """Starts a pending training run summary in status requested."""
    return PendingTrainingRunSummary(
        code=code,
        label=label,
        sample_rate=0.0,
        channel="",
        owner_team="",
        status=PendingTrainingRunSummaryStatus.REQUESTED,
    )


class PendingTrainingRunSummaryRule(Protocol):
    """A rule a pending training run summary must pass. Check returns its problems, or none."""

    def check(self, item: PendingTrainingRunSummary) -> list[str]: ...


@dataclass
class PendingTrainingRunSummaryCodeLengthRule:
    max_length: int

    def check(self, item: PendingTrainingRunSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTrainingRunSummaryCodePrefixRule:
    prefix: str

    def check(self, item: PendingTrainingRunSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingTrainingRunSummaryChannelLengthRule:
    max_length: int

    def check(self, item: PendingTrainingRunSummary) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTrainingRunSummaryValidator:
    """Runs every rule of a pending training run summary."""

    rules: list[PendingTrainingRunSummaryRule]

    def validate(self, item: PendingTrainingRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingTrainingRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTrainingRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_training_run_summary_validator() -> PendingTrainingRunSummaryValidator:
    return PendingTrainingRunSummaryValidator(
        rules=[PendingTrainingRunSummaryCodeLengthRule(max_length=3600), PendingTrainingRunSummaryCodePrefixRule(prefix="X"), PendingTrainingRunSummaryChannelLengthRule(max_length=16)],
    )


@dataclass
class PendingTrainingRunSummaryReport:
    """Totals of pending training run summaries by channel."""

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


def build_pending_training_run_summary_report(
    title: str,
    items: list[PendingTrainingRunSummary],
    clock: Clock,
) -> PendingTrainingRunSummaryReport:
    groups: dict[str, list[PendingTrainingRunSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingTrainingRunSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingTrainingRunSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_training_run_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_pending_training_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-training-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_evaluation_assignments_for_summary(
    items: list[BatchedEvaluationAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_pending_training_run_summaries_from_assignment(
    items: list[BatchedEvaluationAssignment],
) -> list[PendingTrainingRunSummary]:
    out: list[PendingTrainingRunSummary] = []
    for item in items:
        derived = new_pending_training_run_summary(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_pending_training_run_summary(item: PendingTrainingRunSummary) -> str:
    return evaluation_digest_bucket(item.measured_value())


def summarize_lenient_training_run_snapshots_for_summary(
    items: list[LenientTrainingRunSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_pending_training_run_summaries_from_snapshot(
    items: list[LenientTrainingRunSnapshot],
) -> list[PendingTrainingRunSummary]:
    out: list[PendingTrainingRunSummary] = []
    for item in items:
        derived = new_pending_training_run_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_pending_training_run_summary(item: PendingTrainingRunSummary) -> str:
    return default_training_run_assignment_bucket(item.measured_value())
