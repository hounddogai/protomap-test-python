"""Batched evaluation notices: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_group.deployment_assignment import classify_deployment_assignment
from acme_data.domains.mlops.deployment.deployment_group.deployment_variance import DeploymentVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedEvaluationNoticeStatus(StrEnum):
    """Where a batched evaluation notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedEvaluationNotice:
    """A batched evaluation notice. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    external_ref: str
    partition: str
    model_id: str
    quantity: int
    accuracy: float
    capacity: int
    description: str
    ends_at: int
    status: BatchedEvaluationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedEvaluationNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedEvaluationNoticeStatus) -> bool:
        match self.status:
            case BatchedEvaluationNoticeStatus.DRAFT:
                match next_:
                    case BatchedEvaluationNoticeStatus.PENDING | BatchedEvaluationNoticeStatus.SUSPENDED:
                        return True
                return False
            case BatchedEvaluationNoticeStatus.PENDING:
                return next_ == BatchedEvaluationNoticeStatus.SUSPENDED
            case BatchedEvaluationNoticeStatus.ACTIVE:
                return next_ == BatchedEvaluationNoticeStatus.SUSPENDED or next_ == BatchedEvaluationNoticeStatus.CLOSED
            case BatchedEvaluationNoticeStatus.SUSPENDED:
                return next_ == BatchedEvaluationNoticeStatus.CLOSED
        return False

    def move_to(self, next_: BatchedEvaluationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched evaluation notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.capacity), 2)

    def copy(self) -> BatchedEvaluationNotice:
        return BatchedEvaluationNotice(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            external_ref=self.external_ref,
            partition=self.partition,
            model_id=self.model_id,
            quantity=self.quantity,
            accuracy=self.accuracy,
            capacity=self.capacity,
            description=self.description,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_evaluation_notice(code: str, label: str) -> BatchedEvaluationNotice:
    """Starts a batched evaluation notice in status draft."""
    return BatchedEvaluationNotice(
        code=code,
        label=label,
        duration_minutes=0,
        external_ref="",
        partition="",
        model_id="",
        quantity=0,
        accuracy=0.0,
        capacity=0,
        description="",
        ends_at=0,
        status=BatchedEvaluationNoticeStatus.DRAFT,
    )


class BatchedEvaluationNoticeRule(Protocol):
    """A rule a batched evaluation notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedEvaluationNotice) -> list[str]: ...


@dataclass
class BatchedEvaluationNoticeCodePrefixRule:
    prefix: str

    def check(self, item: BatchedEvaluationNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedEvaluationNoticeCodeLengthRule:
    max_length: int

    def check(self, item: BatchedEvaluationNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedEvaluationNoticeLabelLengthRule:
    max_length: int

    def check(self, item: BatchedEvaluationNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedEvaluationNoticeRequiredExternalRefRule:
    message: str

    def check(self, item: BatchedEvaluationNotice) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedEvaluationNoticeValidator:
    """Runs every rule of a batched evaluation notice."""

    rules: list[BatchedEvaluationNoticeRule]

    def validate(self, item: BatchedEvaluationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedEvaluationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedEvaluationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_evaluation_notice_validator() -> BatchedEvaluationNoticeValidator:
    return BatchedEvaluationNoticeValidator(
        rules=[BatchedEvaluationNoticeCodePrefixRule(prefix="Q"), BatchedEvaluationNoticeCodeLengthRule(max_length=255), BatchedEvaluationNoticeLabelLengthRule(max_length=120), BatchedEvaluationNoticeRequiredExternalRefRule(message="batched evaluation notice needs an entry")],
    )


@dataclass
class BatchedEvaluationNoticeView:
    """How screens and exports show a batched evaluation notice."""

    code: str
    label_text: str
    duration_minutes: str
    external_ref: str
    partition_text: str
    model_id: str
    quantity: str
    accuracy: str
    capacity: str
    description: str
    ends_at: str
    status_label: str


def to_batched_evaluation_notice_view(item: BatchedEvaluationNotice) -> BatchedEvaluationNoticeView:
    return BatchedEvaluationNoticeView(
        code=item.code,
        label_text=truncate(item.label, 40),
        duration_minutes=str(item.duration_minutes),
        external_ref=item.external_ref,
        partition_text=item.partition,
        model_id=item.model_id,
        quantity=str(item.quantity),
        accuracy=format(item.accuracy, ".2f"),
        capacity=str(item.capacity),
        description=item.description,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_evaluation_notice_views(items: list[BatchedEvaluationNotice]) -> list[BatchedEvaluationNoticeView]:
    views: list[BatchedEvaluationNoticeView] = []
    for item in items:
        views.append(to_batched_evaluation_notice_view(item))
    return views


def sum_batched_evaluation_notice_view(view: BatchedEvaluationNoticeView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_quantity = int(view.quantity)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_duration_minutes) + float(parsed_quantity) + parsed_accuracy


@dataclass
class BatchedEvaluationNoticeReport:
    """Totals of batched evaluation notices by label."""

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


def build_batched_evaluation_notice_report(
    title: str,
    items: list[BatchedEvaluationNotice],
    clock: Clock,
) -> BatchedEvaluationNoticeReport:
    groups: dict[str, list[BatchedEvaluationNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedEvaluationNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return BatchedEvaluationNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_batched_evaluation_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-evaluation-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_evaluation_notice(score: float) -> str:
    """Names the band a batched evaluation notice score falls in."""
    if score < 1.4:
        return "low"
    if score < 24.9:
        return "elevated"
    if score < 29.8:
        return "high"
    if score < 98.1:
        return "medium"
    return "ok"


def batched_evaluation_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76762.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76762.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_deployment_variances_for_notice(items: list[DeploymentVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_batched_evaluation_notices_from_variance(
    items: list[DeploymentVariance],
) -> list[BatchedEvaluationNotice]:
    out: list[BatchedEvaluationNotice] = []
    for item in items:
        derived = new_batched_evaluation_notice(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_batched_evaluation_notice(item: BatchedEvaluationNotice) -> str:
    return classify_deployment_assignment(item.effective_load())
