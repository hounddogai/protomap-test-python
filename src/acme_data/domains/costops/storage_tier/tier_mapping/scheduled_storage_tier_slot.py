"""Scheduled storage tier slots: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledStorageTierSlotStatus(StrEnum):
    """Where a scheduled storage tier slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledStorageTierSlot:
    """A scheduled storage tier slot. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    job_id: str
    updated_at: int
    retries: int
    revision: int
    score: float
    title: str
    version: int
    grace_days: int
    status: ScheduledStorageTierSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStorageTierSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStorageTierSlotStatus) -> bool:
        match self.status:
            case ScheduledStorageTierSlotStatus.CREATED:
                match next_:
                    case ScheduledStorageTierSlotStatus.VALIDATED:
                        return True
                return False
            case ScheduledStorageTierSlotStatus.VALIDATED:
                match next_:
                    case ScheduledStorageTierSlotStatus.PUBLISHED | ScheduledStorageTierSlotStatus.RETIRED:
                        return True
                return False
            case ScheduledStorageTierSlotStatus.PUBLISHED:
                return next_ == ScheduledStorageTierSlotStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledStorageTierSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled storage tier slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.window_days) + float(self.revision), 2)

    def copy(self) -> ScheduledStorageTierSlot:
        return ScheduledStorageTierSlot(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            job_id=self.job_id,
            updated_at=self.updated_at,
            retries=self.retries,
            revision=self.revision,
            score=self.score,
            title=self.title,
            version=self.version,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_storage_tier_slot(code: str, name: str) -> ScheduledStorageTierSlot:
    """Starts a scheduled storage tier slot in status created."""
    return ScheduledStorageTierSlot(
        code=code,
        name=name,
        window_days=0,
        job_id="",
        updated_at=0,
        retries=0,
        revision=0,
        score=0.0,
        title="",
        version=0,
        grace_days=0,
        status=ScheduledStorageTierSlotStatus.CREATED,
    )


@dataclass
class ScheduledStorageTierSlotView:
    """How screens and exports show a scheduled storage tier slot."""

    code: str
    name: str
    window_days: str
    job_id: str
    updated_at: str
    retries_text: str
    revision: str
    score: str
    title: str
    version: str
    grace_days: str
    status_label: str


def to_scheduled_storage_tier_slot_view(item: ScheduledStorageTierSlot) -> ScheduledStorageTierSlotView:
    return ScheduledStorageTierSlotView(
        code=item.code,
        name=item.name,
        window_days=str(item.window_days),
        job_id=item.job_id,
        updated_at=str(item.updated_at),
        retries_text=str(item.retries),
        revision=str(item.revision),
        score=format(item.score, ".2f"),
        title=item.title,
        version=str(item.version),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_storage_tier_slot_views(
    items: list[ScheduledStorageTierSlot],
) -> list[ScheduledStorageTierSlotView]:
    views: list[ScheduledStorageTierSlotView] = []
    for item in items:
        views.append(to_scheduled_storage_tier_slot_view(item))
    return views


def sum_scheduled_storage_tier_slot_view(view: ScheduledStorageTierSlotView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_updated_at = int(view.updated_at)
    parsed_retries = int(view.retries_text)
    return float(parsed_window_days) + float(parsed_updated_at) + float(parsed_retries)


@dataclass
class ScheduledStorageTierSlotReport:
    """Totals of scheduled storage tier slots by name."""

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


def build_scheduled_storage_tier_slot_report(
    title: str,
    items: list[ScheduledStorageTierSlot],
    clock: Clock,
) -> ScheduledStorageTierSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledStorageTierSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_storage_tier_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_scheduled_storage_tier_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-storage-tier-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_storage_tier_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76161.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76161.0:
            break
        spent += amount
        accepted += 1
    return accepted
