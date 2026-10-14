"""Capped chargeback notices: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.cycle.budget_cycle import budget_cycle_bucket
from acme_data.domains.costops.budget.cycle.fallback_budget_assignment import FallbackBudgetAssignment
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class CappedChargebackNoticeStatus(StrEnum):
    """Where a capped chargeback notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedChargebackNotice:
    """The record of a capped chargeback notice and its current status."""

    code: str
    label: str
    contact_email: str
    name: str
    country: str
    reviewer: str
    owner_id: str
    discount: float
    bytes_scanned: int
    expires_at: int
    category: str
    status: CappedChargebackNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedChargebackNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedChargebackNoticeStatus) -> bool:
        match self.status:
            case CappedChargebackNoticeStatus.PLANNED:
                match next_:
                    case CappedChargebackNoticeStatus.COMPLETED:
                        return True
                return False
            case CappedChargebackNoticeStatus.SCHEDULED:
                return next_ == CappedChargebackNoticeStatus.COMPLETED
            case CappedChargebackNoticeStatus.IN_PROGRESS:
                return next_ == CappedChargebackNoticeStatus.COMPLETED or next_ == CappedChargebackNoticeStatus.CANCELLED
            case CappedChargebackNoticeStatus.COMPLETED:
                match next_:
                    case CappedChargebackNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedChargebackNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped chargeback notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(self.discount + float(self.bytes_scanned), 2)

    def copy(self) -> CappedChargebackNotice:
        return CappedChargebackNotice(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            name=self.name,
            country=self.country,
            reviewer=self.reviewer,
            owner_id=self.owner_id,
            discount=self.discount,
            bytes_scanned=self.bytes_scanned,
            expires_at=self.expires_at,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_chargeback_notice(code: str, label: str) -> CappedChargebackNotice:
    """Starts a capped chargeback notice in status planned."""
    return CappedChargebackNotice(
        code=code,
        label=label,
        contact_email="",
        name="",
        country="",
        reviewer="",
        owner_id="",
        discount=0.0,
        bytes_scanned=0,
        expires_at=0,
        category="",
        status=CappedChargebackNoticeStatus.PLANNED,
    )


class CappedChargebackNoticeStep(Protocol):
    """One step of the capped chargeback notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedChargebackNotice, value: float) -> float: ...


@dataclass
class FlaggedCappedChargebackNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedChargebackNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedChargebackNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedChargebackNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedChargebackNoticeBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: CappedChargebackNotice, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CappedChargebackNoticeEngine:
    """Runs the capped chargeback notice steps in order and keeps a trace of each."""

    steps: list[CappedChargebackNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedChargebackNotice) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedChargebackNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_chargeback_notice_engine(flags: Registry) -> CappedChargebackNoticeEngine:
    return CappedChargebackNoticeEngine(
        steps=[FlaggedCappedChargebackNoticeAdjuster(flags=flags, flag="capped-chargeback-notice-global", percent=6.9), PercentCappedChargebackNoticeAdjuster(percent=23.3), CappedChargebackNoticeBytesScannedOffsetAdjuster(weight=1.3)],
        trace=[],
        floor=1.5,
        ceiling=99054.8,
    )


def normalize_capped_chargeback_notice_code(code: str) -> str:
    """Puts a capped chargeback notice code in its canonical CCN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCN-"):
        return clean
    return f"CCN-{clean.replace(' ', '-')}"


def capped_chargeback_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_capped_chargeback_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_budget_assignments_for_notice(items: list[FallbackBudgetAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_capped_chargeback_notices_from_assignment(
    items: list[FallbackBudgetAssignment],
) -> list[CappedChargebackNotice]:
    out: list[CappedChargebackNotice] = []
    for item in items:
        derived = new_capped_chargeback_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_capped_chargeback_notice(item: CappedChargebackNotice) -> str:
    return budget_cycle_bucket(item.projected_total())
