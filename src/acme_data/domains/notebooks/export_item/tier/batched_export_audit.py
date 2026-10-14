"""Batched export audits: the record, its views, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.notebooks.export_item.agreement.export_agreement import (
    ExportAgreement,
    export_agreement_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedExportAuditStatus(StrEnum):
    """Where a batched export audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedExportAudit:
    """The record of a batched export audit and its current status."""

    code: str
    label: str
    region: str
    ends_at: int
    sequence: int
    tags: list[str]
    channel: str
    status: BatchedExportAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExportAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedExportAuditStatus) -> bool:
        match self.status:
            case BatchedExportAuditStatus.OPEN:
                match next_:
                    case BatchedExportAuditStatus.IN_REVIEW | BatchedExportAuditStatus.REOPENED:
                        return True
                return False
            case BatchedExportAuditStatus.IN_REVIEW:
                match next_:
                    case BatchedExportAuditStatus.RESOLVED | BatchedExportAuditStatus.REOPENED:
                        return True
                return False
            case BatchedExportAuditStatus.RESOLVED:
                return next_ == BatchedExportAuditStatus.REOPENED or next_ == BatchedExportAuditStatus.ARCHIVED
            case BatchedExportAuditStatus.REOPENED:
                match next_:
                    case BatchedExportAuditStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedExportAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched export audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.sequence) - float(self.ends_at), 2)

    def copy(self) -> BatchedExportAudit:
        return BatchedExportAudit(
            code=self.code,
            label=self.label,
            region=self.region,
            ends_at=self.ends_at,
            sequence=self.sequence,
            tags=self.tags,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_export_audit(code: str, label: str) -> BatchedExportAudit:
    """Starts a batched export audit in status open."""
    return BatchedExportAudit(
        code=code,
        label=label,
        region="",
        ends_at=0,
        sequence=0,
        tags=[],
        channel="",
        status=BatchedExportAuditStatus.OPEN,
    )


@dataclass
class BatchedExportAuditView:
    """How screens and exports show a batched export audit."""

    code: str
    label_text: str
    region: str
    ends_at: str
    sequence: str
    channel: str
    status_label: str


def to_batched_export_audit_view(item: BatchedExportAudit) -> BatchedExportAuditView:
    return BatchedExportAuditView(
        code=item.code,
        label_text=item.label,
        region=item.region,
        ends_at=str(item.ends_at),
        sequence=str(item.sequence),
        channel=truncate(item.channel, 120),
        status_label=f"{item.status}".upper(),
    )


def to_batched_export_audit_views(items: list[BatchedExportAudit]) -> list[BatchedExportAuditView]:
    views: list[BatchedExportAuditView] = []
    for item in items:
        views.append(to_batched_export_audit_view(item))
    return views


def sum_batched_export_audit_view(view: BatchedExportAuditView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_sequence = int(view.sequence)
    return float(parsed_ends_at) + float(parsed_sequence)


@dataclass
class BatchedExportAuditReport:
    """Totals of batched export audits by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_batched_export_audit_report(
    title: str,
    items: list[BatchedExportAudit],
    clock: Clock,
) -> BatchedExportAuditReport:
    groups: dict[str, list[BatchedExportAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedExportAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return BatchedExportAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_export_audit(score: float) -> str:
    """Names the band a batched export audit score falls in."""
    if score < 3.1:
        return "critical"
    if score < 41.3:
        return "low"
    if score < 70.2:
        return "watch"
    return "ok"


def probe_batched_export_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-export-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_export_agreements_for_audit(items: list[ExportAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_export_audits_from_agreement(items: list[ExportAgreement]) -> list[BatchedExportAudit]:
    out: list[BatchedExportAudit] = []
    for item in items:
        derived = new_batched_export_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_batched_export_audit(item: BatchedExportAudit) -> float:
    return export_agreement_weight(5, True)
