"""Sync run ledgers: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.snapshot.mapping_exception import MappingException
from acme_data.domains.ingestion.mapping.snapshot.mapping_snapshot import normalize_mapping_snapshot_code
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class SyncRunLedgerStatus(StrEnum):
    """Where a sync run ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SyncRunLedger:
    """A sync run ledger as the sync run team keeps it."""

    code: str
    label: str
    notes: str
    visible: bool
    updated_at: int
    segment: str
    title: str
    approved: bool
    ends_at: int
    status: SyncRunLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SyncRunLedgerStatus) -> bool:
        match self.status:
            case SyncRunLedgerStatus.IDLE:
                return next_ == SyncRunLedgerStatus.READY or next_ == SyncRunLedgerStatus.DRAINING
            case SyncRunLedgerStatus.WARMING:
                match next_:
                    case SyncRunLedgerStatus.DRAINING:
                        return True
                return False
            case SyncRunLedgerStatus.READY:
                match next_:
                    case SyncRunLedgerStatus.DRAINING | SyncRunLedgerStatus.STOPPED:
                        return True
                return False
            case SyncRunLedgerStatus.DRAINING:
                return next_ == SyncRunLedgerStatus.STOPPED
        return False

    def move_to(self, next_: SyncRunLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(float(self.updated_at) + float(self.ends_at), 2)

    def copy(self) -> SyncRunLedger:
        return SyncRunLedger(
            code=self.code,
            label=self.label,
            notes=self.notes,
            visible=self.visible,
            updated_at=self.updated_at,
            segment=self.segment,
            title=self.title,
            approved=self.approved,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_sync_run_ledger(code: str, label: str) -> SyncRunLedger:
    """Starts a sync run ledger in status idle."""
    return SyncRunLedger(
        code=code,
        label=label,
        notes="",
        visible=False,
        updated_at=0,
        segment="",
        title="",
        approved=False,
        ends_at=0,
        status=SyncRunLedgerStatus.IDLE,
    )


class SyncRunLedgerFactor(Protocol):
    """One step of the sync run ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunLedger, value: float) -> float: ...


@dataclass
class SegmentSyncRunLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SyncRunLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSyncRunLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SyncRunLedgerEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: SyncRunLedger, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentSyncRunLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSyncRunLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunLedgerEngine:
    """Runs the sync run ledger steps in order and keeps a trace of each."""

    steps: list[SyncRunLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunLedger) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_ledger_engine(flags: Registry) -> SyncRunLedgerEngine:
    return SyncRunLedgerEngine(
        steps=[SegmentSyncRunLedgerAdjuster(factors={"north": 1.27, "west": 1.15, "south": 0.85}), MinimumSyncRunLedgerAdjuster(minimum=9.8), SyncRunLedgerEndsAtOffsetAdjuster(weight=1.17), PercentSyncRunLedgerAdjuster(percent=-4.7), FlaggedSyncRunLedgerAdjuster(flags=flags, flag="sync-run-ledger-fallback", percent=-3.0)],
        trace=[],
        floor=1.7,
        ceiling=96964.7,
    )


def merge_sync_run_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_mapping_exceptions_for_ledger(items: list[MappingException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_sync_run_ledgers_from_exception(items: list[MappingException]) -> list[SyncRunLedger]:
    out: list[SyncRunLedger] = []
    for item in items:
        derived = new_sync_run_ledger(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_sync_run_ledger(item: SyncRunLedger) -> str:
    return normalize_mapping_snapshot_code(item.code)
