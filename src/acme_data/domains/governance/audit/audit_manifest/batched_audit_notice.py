"""Batched audit notices: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_segment.adaptive_audit_score import AdaptiveAuditScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedAuditNoticeStatus(StrEnum):
    """Where a batched audit notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedAuditNotice:
    """One batched audit notice, with what the planners need to act on it."""

    code: str
    name: str
    updated_at: int
    archived: bool
    ends_at: int
    accuracy: float
    cost: float
    dataset_id: str
    rate: float
    quantity: int
    status: BatchedAuditNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditNoticeStatus) -> bool:
        match self.status:
            case BatchedAuditNoticeStatus.DRAFT:
                return next_ == BatchedAuditNoticeStatus.ACTIVE or next_ == BatchedAuditNoticeStatus.CLOSED
            case BatchedAuditNoticeStatus.PENDING:
                return next_ == BatchedAuditNoticeStatus.ACTIVE or next_ == BatchedAuditNoticeStatus.CLOSED
            case BatchedAuditNoticeStatus.ACTIVE:
                match next_:
                    case BatchedAuditNoticeStatus.SUSPENDED:
                        return True
                return False
            case BatchedAuditNoticeStatus.SUSPENDED:
                return next_ == BatchedAuditNoticeStatus.CLOSED
        return False

    def move_to(self, next_: BatchedAuditNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'batched audit notice'} {self.code}"

    def net_volume(self) -> float:
        return round(self.rate + float(self.updated_at), 2)

    def copy(self) -> BatchedAuditNotice:
        return BatchedAuditNotice(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            archived=self.archived,
            ends_at=self.ends_at,
            accuracy=self.accuracy,
            cost=self.cost,
            dataset_id=self.dataset_id,
            rate=self.rate,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_audit_notice(code: str, name: str) -> BatchedAuditNotice:
    """Starts a batched audit notice in status draft."""
    return BatchedAuditNotice(
        code=code,
        name=name,
        updated_at=0,
        archived=False,
        ends_at=0,
        accuracy=0.0,
        cost=0.0,
        dataset_id="",
        rate=0.0,
        quantity=0,
        status=BatchedAuditNoticeStatus.DRAFT,
    )


class BatchedAuditNoticeRule(Protocol):
    """A rule a batched audit notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditNotice) -> list[str]: ...


@dataclass
class BatchedAuditNoticeArchivedGuardRule:
    limit: int

    def check(self, item: BatchedAuditNotice) -> list[str]:
        if item.archived and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class BatchedAuditNoticeCodeLengthRule:
    max_length: int

    def check(self, item: BatchedAuditNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAuditNoticeCostRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditNotice) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAuditNoticeAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: BatchedAuditNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is too long"]
        return []


@dataclass
class BatchedAuditNoticeCodePrefixRule:
    prefix: str

    def check(self, item: BatchedAuditNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedAuditNoticeValidator:
    """Runs every rule of a batched audit notice."""

    rules: list[BatchedAuditNoticeRule]

    def validate(self, item: BatchedAuditNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedAuditNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_notice_validator() -> BatchedAuditNoticeValidator:
    return BatchedAuditNoticeValidator(
        rules=[BatchedAuditNoticeArchivedGuardRule(limit=1000), BatchedAuditNoticeCodeLengthRule(max_length=16), BatchedAuditNoticeCostRangeRule(min=4.7, max=2813.1), BatchedAuditNoticeAllowedDatasetIdRule(allowed=["manual", "capped", "batched"]), BatchedAuditNoticeCodePrefixRule(prefix="X")],
    )


@dataclass
class BatchedAuditNoticeReport:
    """Totals of batched audit notices by name."""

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


def build_batched_audit_notice_report(
    title: str,
    items: list[BatchedAuditNotice],
    clock: Clock,
) -> BatchedAuditNoticeReport:
    groups: dict[str, list[BatchedAuditNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedAuditNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return BatchedAuditNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_batched_audit_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-audit-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_audit_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def batched_audit_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_audit_scores_for_notice(items: list[AdaptiveAuditScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_audit_notices_from_score(items: list[AdaptiveAuditScore]) -> list[BatchedAuditNotice]:
    out: list[BatchedAuditNotice] = []
    for item in items:
        derived = new_batched_audit_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out
