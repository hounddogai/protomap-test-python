"""Warehouse credit audits: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditAuditStatus(StrEnum):
    """Where a warehouse credit audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditAudit:
    """A warehouse credit audit. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    category: str
    channel: str
    rate: float
    watermark: int
    retries: int
    limit: int
    accuracy: float
    owner_id: str
    status: WarehouseCreditAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditAuditStatus) -> bool:
        match self.status:
            case WarehouseCreditAuditStatus.DRAFT:
                match next_:
                    case WarehouseCreditAuditStatus.ACTIVE | WarehouseCreditAuditStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditAuditStatus.PENDING:
                match next_:
                    case WarehouseCreditAuditStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditAuditStatus.ACTIVE:
                return next_ == WarehouseCreditAuditStatus.SUSPENDED
            case WarehouseCreditAuditStatus.SUSPENDED:
                return next_ == WarehouseCreditAuditStatus.CLOSED
        return False

    def move_to(self, next_: WarehouseCreditAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(float(self.watermark) - self.accuracy, 2)

    def copy(self) -> WarehouseCreditAudit:
        return WarehouseCreditAudit(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            category=self.category,
            channel=self.channel,
            rate=self.rate,
            watermark=self.watermark,
            retries=self.retries,
            limit=self.limit,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_warehouse_credit_audit(code: str, name: str) -> WarehouseCreditAudit:
    """Starts a warehouse credit audit in status draft."""
    return WarehouseCreditAudit(
        code=code,
        name=name,
        batch_size=0,
        category="",
        channel="",
        rate=0.0,
        watermark=0,
        retries=0,
        limit=0,
        accuracy=0.0,
        owner_id="",
        status=WarehouseCreditAuditStatus.DRAFT,
    )


@dataclass
class WarehouseCreditAuditView:
    """How screens and exports show a warehouse credit audit."""

    code: str
    name_text: str
    batch_size_text: str
    category: str
    channel_text: str
    rate: str
    watermark_text: str
    retries: str
    limit_text: str
    accuracy: str
    owner_id: str
    status_label: str


def to_warehouse_credit_audit_view(item: WarehouseCreditAudit) -> WarehouseCreditAuditView:
    return WarehouseCreditAuditView(
        code=truncate(item.code, 64),
        name_text=item.name,
        batch_size_text=str(item.batch_size),
        category=item.category,
        channel_text=truncate(item.channel, 40),
        rate=format(item.rate, ".2f"),
        watermark_text=str(item.watermark),
        retries=str(item.retries),
        limit_text=str(item.limit),
        accuracy=format(item.accuracy, ".2f"),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_audit_views(items: list[WarehouseCreditAudit]) -> list[WarehouseCreditAuditView]:
    views: list[WarehouseCreditAuditView] = []
    for item in items:
        views.append(to_warehouse_credit_audit_view(item))
    return views


def sum_warehouse_credit_audit_view(view: WarehouseCreditAuditView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_rate = float(view.rate)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_batch_size) + parsed_rate + float(parsed_watermark)


@dataclass
class WarehouseCreditAuditReport:
    """Totals of warehouse credit audits by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_warehouse_credit_audit_report(
    title: str,
    items: list[WarehouseCreditAudit],
    clock: Clock,
) -> WarehouseCreditAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def warehouse_credit_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_warehouse_credit_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
