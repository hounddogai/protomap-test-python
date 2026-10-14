"""Scheduled query plan templates: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledQueryPlanTemplateStatus(StrEnum):
    """Where a scheduled query plan template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledQueryPlanTemplate:
    """A scheduled query plan template. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    phone: str
    bytes_scanned: int
    status: ScheduledQueryPlanTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryPlanTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryPlanTemplateStatus) -> bool:
        match self.status:
            case ScheduledQueryPlanTemplateStatus.DRAFT:
                match next_:
                    case ScheduledQueryPlanTemplateStatus.CLOSED:
                        return True
                return False
            case ScheduledQueryPlanTemplateStatus.PENDING:
                match next_:
                    case ScheduledQueryPlanTemplateStatus.ACTIVE | ScheduledQueryPlanTemplateStatus.CLOSED:
                        return True
                return False
            case ScheduledQueryPlanTemplateStatus.ACTIVE:
                return next_ == ScheduledQueryPlanTemplateStatus.SUSPENDED or next_ == ScheduledQueryPlanTemplateStatus.CLOSED
            case ScheduledQueryPlanTemplateStatus.SUSPENDED:
                return next_ == ScheduledQueryPlanTemplateStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledQueryPlanTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query plan template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> ScheduledQueryPlanTemplate:
        return ScheduledQueryPlanTemplate(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            phone=self.phone,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_query_plan_template(code: str, title: str) -> ScheduledQueryPlanTemplate:
    """Starts a scheduled query plan template in status draft."""
    return ScheduledQueryPlanTemplate(
        code=code,
        title=title,
        job_id="",
        phone="",
        bytes_scanned=0,
        status=ScheduledQueryPlanTemplateStatus.DRAFT,
    )


@dataclass
class ScheduledQueryPlanTemplateView:
    """How screens and exports show a scheduled query plan template."""

    code_text: str
    title: str
    job_id: str
    phone: str
    bytes_scanned: str
    status_label: str


def to_scheduled_query_plan_template_view(item: ScheduledQueryPlanTemplate) -> ScheduledQueryPlanTemplateView:
    return ScheduledQueryPlanTemplateView(
        code_text=item.code,
        title=truncate(item.title, 80),
        job_id=item.job_id,
        phone=truncate(item.phone, 80),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_query_plan_template_views(
    items: list[ScheduledQueryPlanTemplate],
) -> list[ScheduledQueryPlanTemplateView]:
    views: list[ScheduledQueryPlanTemplateView] = []
    for item in items:
        views.append(to_scheduled_query_plan_template_view(item))
    return views


def sum_scheduled_query_plan_template_view(view: ScheduledQueryPlanTemplateView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class ScheduledQueryPlanTemplateReport:
    """Totals of scheduled query plan templates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_query_plan_template_report(
    title: str,
    items: list[ScheduledQueryPlanTemplate],
    clock: Clock,
) -> ScheduledQueryPlanTemplateReport:
    groups: dict[str, list[ScheduledQueryPlanTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledQueryPlanTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduledQueryPlanTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_query_plan_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-query-plan-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_query_plan_template_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
