"""Storage tier notices: the record, its calculation, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_preference import (
    normalize_warehouse_credit_preference_code,
)
from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_summary import WarehouseCreditSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierNoticeStatus(StrEnum):
    """Where a storage tier notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StorageTierNotice:
    """One storage tier notice, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    notes: str
    checksum: str
    score: float
    status: StorageTierNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StorageTierNoticeStatus) -> bool:
        match self.status:
            case StorageTierNoticeStatus.NEW:
                return next_ == StorageTierNoticeStatus.RUNNING
            case StorageTierNoticeStatus.QUEUED:
                match next_:
                    case StorageTierNoticeStatus.DONE | StorageTierNoticeStatus.FAILED:
                        return True
                return False
            case StorageTierNoticeStatus.RUNNING:
                return next_ == StorageTierNoticeStatus.FAILED
            case StorageTierNoticeStatus.DONE:
                match next_:
                    case StorageTierNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> StorageTierNotice:
        return StorageTierNotice(
            code=self.code,
            title=self.title,
            source=self.source,
            notes=self.notes,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_storage_tier_notice(code: str, title: str) -> StorageTierNotice:
    """Starts a storage tier notice in status new."""
    return StorageTierNotice(
        code=code,
        title=title,
        source="",
        notes="",
        checksum="",
        score=0.0,
        status=StorageTierNoticeStatus.NEW,
    )


class StorageTierNoticeModifier(Protocol):
    """One step of the storage tier notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierNotice, value: float) -> float: ...


@dataclass
class CapStorageTierNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStorageTierNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStorageTierNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStorageTierNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStorageTierNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StorageTierNoticeEngine:
    """Runs the storage tier notice steps in order and keeps a trace of each."""

    steps: list[StorageTierNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_notice_engine(flags: Registry) -> StorageTierNoticeEngine:
    return StorageTierNoticeEngine(
        steps=[CapStorageTierNoticeAdjuster(cap=39438.0), RoundingStorageTierNoticeAdjuster(step=0.05), FlaggedStorageTierNoticeAdjuster(flags=flags, flag="storage-tier-notice-scheduled", percent=7.0), TieredStorageTierNoticeAdjuster(bounds=[2807.0, 7982.0], rates=[0.94, 0.87]), MinimumStorageTierNoticeAdjuster(minimum=3.9)],
        trace=[],
        floor=2.5,
        ceiling=73431.0,
    )


@dataclass
class StorageTierNoticeView:
    """How screens and exports show a storage tier notice."""

    code: str
    title: str
    source: str
    notes: str
    checksum_text: str
    score_text: str
    status_label: str


def to_storage_tier_notice_view(item: StorageTierNotice) -> StorageTierNoticeView:
    return StorageTierNoticeView(
        code=item.code,
        title=item.title,
        source=truncate(item.source, 64),
        notes=item.notes,
        checksum_text=item.checksum,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_notice_views(items: list[StorageTierNotice]) -> list[StorageTierNoticeView]:
    views: list[StorageTierNoticeView] = []
    for item in items:
        views.append(to_storage_tier_notice_view(item))
    return views


def sum_storage_tier_notice_view(view: StorageTierNoticeView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class StorageTierNoticeReport:
    """Totals of storage tier notices by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_storage_tier_notice_report(
    title: str,
    items: list[StorageTierNotice],
    clock: Clock,
) -> StorageTierNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_storage_tier_notice_code(code: str) -> str:
    """Puts a storage tier notice code in its canonical STN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STN-"):
        return clean
    return f"STN-{clean.replace(' ', '-')}"


def storage_tier_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_warehouse_credit_summaries_for_notice(items: list[WarehouseCreditSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_storage_tier_notices_from_summary(items: list[WarehouseCreditSummary]) -> list[StorageTierNotice]:
    out: list[StorageTierNotice] = []
    for item in items:
        derived = new_storage_tier_notice(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_storage_tier_notice(item: StorageTierNotice) -> str:
    return normalize_warehouse_credit_preference_code(item.code)
