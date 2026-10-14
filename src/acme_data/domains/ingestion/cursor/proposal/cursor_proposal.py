"""Cursor proposals: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.record_item.capped_mapping_record import CappedMappingRecord
from acme_data.domains.ingestion.mapping.record_item.manual_mapping_tier import normalize_manual_mapping_tier_code
from acme_data.domains.ingestion.sync_run.review.sync_run_notice import normalize_sync_run_notice_code
from acme_data.domains.ingestion.sync_run.review.sync_run_window import SyncRunWindow
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CursorProposalStatus(StrEnum):
    """Where a cursor proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorProposal:
    """A cursor proposal as the cursor team keeps it."""

    code: str
    label: str
    ends_at: int
    row_count: int
    priority: int
    country: str
    dataset_id: str
    rate: float
    grace_days: int
    unit: str
    title: str
    status: CursorProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorProposalStatus) -> bool:
        match self.status:
            case CursorProposalStatus.CREATED:
                return next_ == CursorProposalStatus.RETIRED
            case CursorProposalStatus.VALIDATED:
                match next_:
                    case CursorProposalStatus.RETIRED:
                        return True
                return False
            case CursorProposalStatus.PUBLISHED:
                match next_:
                    case CursorProposalStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.priority) + float(self.row_count), 2)

    def copy(self) -> CursorProposal:
        return CursorProposal(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            row_count=self.row_count,
            priority=self.priority,
            country=self.country,
            dataset_id=self.dataset_id,
            rate=self.rate,
            grace_days=self.grace_days,
            unit=self.unit,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cursor_proposal(code: str, label: str) -> CursorProposal:
    """Starts a cursor proposal in status created."""
    return CursorProposal(
        code=code,
        label=label,
        ends_at=0,
        row_count=0,
        priority=0,
        country="",
        dataset_id="",
        rate=0.0,
        grace_days=0,
        unit="",
        title="",
        status=CursorProposalStatus.CREATED,
    )


class CursorProposalModifier(Protocol):
    """One step of the cursor proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorProposal, value: float) -> float: ...


@dataclass
class FlaggedCursorProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCursorProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCursorProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCursorProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CursorProposalEngine:
    """Runs the cursor proposal steps in order and keeps a trace of each."""

    steps: list[CursorProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorProposal) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_proposal_engine(flags: Registry) -> CursorProposalEngine:
    return CursorProposalEngine(
        steps=[FlaggedCursorProposalAdjuster(flags=flags, flag="cursor-proposal-primary", percent=-7.3), PercentCursorProposalAdjuster(percent=19.4), MinimumCursorProposalAdjuster(minimum=20.0), TieredCursorProposalAdjuster(bounds=[555.0, 1038.0, 4156.0, 6488.0], rates=[1.03, 0.87, 0.82, 0.91])],
        trace=[],
        floor=1.2,
        ceiling=76511.9,
    )


@dataclass
class CursorProposalView:
    """How screens and exports show a cursor proposal."""

    code: str
    label: str
    ends_at: str
    row_count: str
    priority: str
    country: str
    dataset_id: str
    rate: str
    grace_days: str
    unit_text: str
    title: str
    status_label: str


def to_cursor_proposal_view(item: CursorProposal) -> CursorProposalView:
    return CursorProposalView(
        code=truncate(item.code, 120),
        label=item.label,
        ends_at=str(item.ends_at),
        row_count=str(item.row_count),
        priority=str(item.priority),
        country=item.country,
        dataset_id=item.dataset_id,
        rate=format(item.rate, ".2f"),
        grace_days=str(item.grace_days),
        unit_text=item.unit,
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_proposal_views(items: list[CursorProposal]) -> list[CursorProposalView]:
    views: list[CursorProposalView] = []
    for item in items:
        views.append(to_cursor_proposal_view(item))
    return views


def sum_cursor_proposal_view(view: CursorProposalView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_row_count = int(view.row_count)
    parsed_priority = int(view.priority)
    return float(parsed_ends_at) + float(parsed_row_count) + float(parsed_priority)


def cursor_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_cursor_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cursor_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_cursor_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_mapping_records_for_proposal(items: list[CappedMappingRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cursor_proposals_from_record(items: list[CappedMappingRecord]) -> list[CursorProposal]:
    out: list[CursorProposal] = []
    for item in items:
        derived = new_cursor_proposal(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_cursor_proposal(item: CursorProposal) -> str:
    return normalize_manual_mapping_tier_code(item.code)


def summarize_sync_run_windows_for_proposal(items: list[SyncRunWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_cursor_proposals_from_window(items: list[SyncRunWindow]) -> list[CursorProposal]:
    out: list[CursorProposal] = []
    for item in items:
        derived = new_cursor_proposal(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_cursor_proposal(item: CursorProposal) -> str:
    return normalize_sync_run_notice_code(item.code)
