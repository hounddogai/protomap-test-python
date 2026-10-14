"""Capped throttle baselines: the record, its policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.ingestion.connector.variance.lenient_connector_target import lenient_connector_target_bucket
from acme_data.domains.ingestion.connector.variance.strict_connector_notice import StrictConnectorNotice
from acme_data.kit.text import normalize


class CappedThrottleBaselineStatus(StrEnum):
    """Where a capped throttle baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedThrottleBaseline:
    """A capped throttle baseline as the throttle team keeps it."""

    code: str
    label: str
    visible: bool
    checksum: str
    starts_at: int
    phone: str
    status: CappedThrottleBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedThrottleBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedThrottleBaselineStatus) -> bool:
        match self.status:
            case CappedThrottleBaselineStatus.PLANNED:
                match next_:
                    case CappedThrottleBaselineStatus.IN_PROGRESS:
                        return True
                return False
            case CappedThrottleBaselineStatus.SCHEDULED:
                match next_:
                    case CappedThrottleBaselineStatus.IN_PROGRESS | CappedThrottleBaselineStatus.CANCELLED:
                        return True
                return False
            case CappedThrottleBaselineStatus.IN_PROGRESS:
                match next_:
                    case CappedThrottleBaselineStatus.COMPLETED:
                        return True
                return False
            case CappedThrottleBaselineStatus.COMPLETED:
                match next_:
                    case CappedThrottleBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedThrottleBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped throttle baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> CappedThrottleBaseline:
        return CappedThrottleBaseline(
            code=self.code,
            label=self.label,
            visible=self.visible,
            checksum=self.checksum,
            starts_at=self.starts_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_throttle_baseline(code: str, label: str) -> CappedThrottleBaseline:
    """Starts a capped throttle baseline in status planned."""
    return CappedThrottleBaseline(
        code=code,
        label=label,
        visible=False,
        checksum="",
        starts_at=0,
        phone="",
        status=CappedThrottleBaselineStatus.PLANNED,
    )


def capped_throttle_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_capped_throttle_baseline_code(code: str) -> str:
    """Puts a capped throttle baseline code in its canonical CTB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CTB-"):
        return clean
    return f"CTB-{clean.replace(' ', '-')}"


def summarize_strict_connector_notices_for_baseline(items: list[StrictConnectorNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_capped_throttle_baselines_from_notice(
    items: list[StrictConnectorNotice],
) -> list[CappedThrottleBaseline]:
    out: list[CappedThrottleBaseline] = []
    for item in items:
        derived = new_capped_throttle_baseline(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_capped_throttle_baseline(item: CappedThrottleBaseline) -> str:
    return lenient_connector_target_bucket(item.measured_value())
