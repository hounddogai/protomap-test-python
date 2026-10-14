"""Cache entry schedules: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_forecast.batched_query_plan_template import (
    batched_query_plan_template_weight,
)
from acme_data.domains.semantic.query_plan.plan_forecast.weighted_query_plan_metric import WeightedQueryPlanMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryScheduleStatus(StrEnum):
    """Where a cache entry schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CacheEntrySchedule:
    """A cache entry schedule. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    archived: bool
    channel: str
    updated_at: int
    contact_email: str
    owner_id: str
    label: str
    priority: int
    status: CacheEntryScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryScheduleStatus) -> bool:
        match self.status:
            case CacheEntryScheduleStatus.IDLE:
                return next_ == CacheEntryScheduleStatus.READY
            case CacheEntryScheduleStatus.WARMING:
                return next_ == CacheEntryScheduleStatus.DRAINING or next_ == CacheEntryScheduleStatus.STOPPED
            case CacheEntryScheduleStatus.READY:
                match next_:
                    case CacheEntryScheduleStatus.DRAINING:
                        return True
                return False
            case CacheEntryScheduleStatus.DRAINING:
                return next_ == CacheEntryScheduleStatus.STOPPED
        return False

    def move_to(self, next_: CacheEntryScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.updated_at) * self.weight, 2)

    def copy(self) -> CacheEntrySchedule:
        return CacheEntrySchedule(
            code=self.code,
            name=self.name,
            weight=self.weight,
            archived=self.archived,
            channel=self.channel,
            updated_at=self.updated_at,
            contact_email=self.contact_email,
            owner_id=self.owner_id,
            label=self.label,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cache_entry_schedule(code: str, name: str) -> CacheEntrySchedule:
    """Starts a cache entry schedule in status idle."""
    return CacheEntrySchedule(
        code=code,
        name=name,
        weight=0.0,
        archived=False,
        channel="",
        updated_at=0,
        contact_email="",
        owner_id="",
        label="",
        priority=0,
        status=CacheEntryScheduleStatus.IDLE,
    )


class CacheEntryScheduleRule(Protocol):
    """A rule a cache entry schedule must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntrySchedule) -> list[str]: ...


@dataclass
class CacheEntryScheduleNameLengthRule:
    max_length: int

    def check(self, item: CacheEntrySchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryScheduleContactEmailLengthRule:
    max_length: int

    def check(self, item: CacheEntrySchedule) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryScheduleAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: CacheEntrySchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class CacheEntryScheduleWeightRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntrySchedule) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class CacheEntrySchedulePriorityRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntrySchedule) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryScheduleValidator:
    """Runs every rule of a cache entry schedule."""

    rules: list[CacheEntryScheduleRule]

    def validate(self, item: CacheEntrySchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntrySchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntrySchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_schedule_validator() -> CacheEntryScheduleValidator:
    return CacheEntryScheduleValidator(
        rules=[CacheEntryScheduleNameLengthRule(max_length=80), CacheEntryScheduleContactEmailLengthRule(max_length=3600), CacheEntryScheduleAllowedContactEmailRule(allowed=["adaptive", "global", "primary"]), CacheEntryScheduleWeightRangeRule(min=9.6, max=2497.0), CacheEntrySchedulePriorityRangeRule(min=3600, max=86400)],
    )


@dataclass
class CacheEntryScheduleView:
    """How screens and exports show a cache entry schedule."""

    code: str
    name_text: str
    weight: str
    archived_text: str
    channel_text: str
    updated_at: str
    contact_email: str
    owner_id: str
    label: str
    priority_text: str
    status_label: str


def to_cache_entry_schedule_view(item: CacheEntrySchedule) -> CacheEntryScheduleView:
    return CacheEntryScheduleView(
        code=item.code,
        name_text=truncate(item.name, 120),
        weight=format(item.weight, ".2f"),
        archived_text=f"{item.archived}",
        channel_text=item.channel,
        updated_at=str(item.updated_at),
        contact_email=item.contact_email,
        owner_id=truncate(item.owner_id, 80),
        label=item.label,
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_schedule_views(items: list[CacheEntrySchedule]) -> list[CacheEntryScheduleView]:
    views: list[CacheEntryScheduleView] = []
    for item in items:
        views.append(to_cache_entry_schedule_view(item))
    return views


def sum_cache_entry_schedule_view(view: CacheEntryScheduleView) -> float:
    parsed_weight = float(view.weight)
    parsed_updated_at = int(view.updated_at)
    parsed_priority = int(view.priority_text)
    return parsed_weight + float(parsed_updated_at) + float(parsed_priority)


@dataclass
class CacheEntryScheduleReport:
    """Totals of cache entry schedules by channel."""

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


def build_cache_entry_schedule_report(
    title: str,
    items: list[CacheEntrySchedule],
    clock: Clock,
) -> CacheEntryScheduleReport:
    groups: dict[str, list[CacheEntrySchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntrySchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return CacheEntryScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_cache_entry_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_cache_entry_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_weighted_query_plan_metrics_for_schedule(items: list[WeightedQueryPlanMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_cache_entry_schedules_from_metric(items: list[WeightedQueryPlanMetric]) -> list[CacheEntrySchedule]:
    out: list[CacheEntrySchedule] = []
    for item in items:
        derived = new_cache_entry_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_cache_entry_schedule(item: CacheEntrySchedule) -> float:
    return batched_query_plan_template_weight(9, True)
