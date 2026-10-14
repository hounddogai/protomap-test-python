"""Scheduled schedule quotas: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.override_item.scheduled_notebook_proposal import (
    scheduled_notebook_proposal_bucket,
)
from acme_data.domains.notebooks.notebook.override_item.weighted_notebook_override import WeightedNotebookOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledScheduleQuotaStatus(StrEnum):
    """Where a scheduled schedule quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledScheduleQuota:
    """The record of a scheduled schedule quota and its current status."""

    code: str
    name: str
    phone: str
    reviewer: str
    summary: str
    amount: float
    status: ScheduledScheduleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledScheduleQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledScheduleQuotaStatus) -> bool:
        match self.status:
            case ScheduledScheduleQuotaStatus.REQUESTED:
                match next_:
                    case ScheduledScheduleQuotaStatus.GRANTED:
                        return True
                return False
            case ScheduledScheduleQuotaStatus.GRANTED:
                match next_:
                    case ScheduledScheduleQuotaStatus.REVOKED:
                        return True
                return False
            case ScheduledScheduleQuotaStatus.REVOKED:
                return next_ == ScheduledScheduleQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledScheduleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schedule quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> ScheduledScheduleQuota:
        return ScheduledScheduleQuota(
            code=self.code,
            name=self.name,
            phone=self.phone,
            reviewer=self.reviewer,
            summary=self.summary,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_schedule_quota(code: str, name: str) -> ScheduledScheduleQuota:
    """Starts a scheduled schedule quota in status requested."""
    return ScheduledScheduleQuota(
        code=code,
        name=name,
        phone="",
        reviewer="",
        summary="",
        amount=0.0,
        status=ScheduledScheduleQuotaStatus.REQUESTED,
    )


class ScheduledScheduleQuotaRule(Protocol):
    """A rule a scheduled schedule quota must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledScheduleQuota) -> list[str]: ...


@dataclass
class ScheduledScheduleQuotaCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledScheduleQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledScheduleQuotaAmountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledScheduleQuota) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledScheduleQuotaCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleQuotaValidator:
    """Runs every rule of a scheduled schedule quota."""

    rules: list[ScheduledScheduleQuotaRule]

    def validate(self, item: ScheduledScheduleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledScheduleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledScheduleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schedule_quota_validator() -> ScheduledScheduleQuotaValidator:
    return ScheduledScheduleQuotaValidator(
        rules=[ScheduledScheduleQuotaCodePrefixRule(prefix="Q"), ScheduledScheduleQuotaAmountRangeRule(min=5.7, max=425.1), ScheduledScheduleQuotaCodeLengthRule(max_length=16)],
    )


@dataclass
class ScheduledScheduleQuotaView:
    """How screens and exports show a scheduled schedule quota."""

    code_text: str
    name_text: str
    phone_text: str
    reviewer: str
    summary: str
    amount_text: str
    status_label: str


def to_scheduled_schedule_quota_view(item: ScheduledScheduleQuota) -> ScheduledScheduleQuotaView:
    return ScheduledScheduleQuotaView(
        code_text=item.code,
        name_text=truncate(item.name, 120),
        phone_text=truncate(item.phone, 120),
        reviewer=truncate(item.reviewer, 40),
        summary=item.summary,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schedule_quota_views(items: list[ScheduledScheduleQuota]) -> list[ScheduledScheduleQuotaView]:
    views: list[ScheduledScheduleQuotaView] = []
    for item in items:
        views.append(to_scheduled_schedule_quota_view(item))
    return views


def sum_scheduled_schedule_quota_view(view: ScheduledScheduleQuotaView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class ScheduledScheduleQuotaReport:
    """Totals of scheduled schedule quotas by name."""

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


def build_scheduled_schedule_quota_report(
    title: str,
    items: list[ScheduledScheduleQuota],
    clock: Clock,
) -> ScheduledScheduleQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledScheduleQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_scheduled_schedule_quota_code(code: str) -> str:
    """Puts a scheduled schedule quota code in its canonical SSQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSQ-"):
        return clean
    return f"SSQ-{clean.replace(' ', '-')}"


def scheduled_schedule_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48836.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48836.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_notebook_overrides_for_quota(items: list[WeightedNotebookOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_scheduled_schedule_quotas_from_override(
    items: list[WeightedNotebookOverride],
) -> list[ScheduledScheduleQuota]:
    out: list[ScheduledScheduleQuota] = []
    for item in items:
        derived = new_scheduled_schedule_quota(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_scheduled_schedule_quota(item: ScheduledScheduleQuota) -> str:
    return scheduled_notebook_proposal_bucket(item.measured_value())
