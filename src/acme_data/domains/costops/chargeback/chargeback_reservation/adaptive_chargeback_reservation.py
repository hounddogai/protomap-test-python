"""Adaptive chargeback reservations: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveChargebackReservationStatus(StrEnum):
    """Where a adaptive chargeback reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveChargebackReservation:
    """The record of a adaptive chargeback reservation and its current status."""

    code: str
    label: str
    attempts: int
    retries: int
    feature_name: str
    batch_size: int
    partition: str
    amount: float
    approved: bool
    expires_at: int
    status: AdaptiveChargebackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveChargebackReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveChargebackReservationStatus) -> bool:
        match self.status:
            case AdaptiveChargebackReservationStatus.NEW:
                match next_:
                    case AdaptiveChargebackReservationStatus.RUNNING | AdaptiveChargebackReservationStatus.FAILED:
                        return True
                return False
            case AdaptiveChargebackReservationStatus.QUEUED:
                return next_ == AdaptiveChargebackReservationStatus.DONE
            case AdaptiveChargebackReservationStatus.RUNNING:
                return next_ == AdaptiveChargebackReservationStatus.FAILED
            case AdaptiveChargebackReservationStatus.DONE:
                match next_:
                    case AdaptiveChargebackReservationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveChargebackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive chargeback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive chargeback reservation'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.retries) + float(self.expires_at), 2)

    def copy(self) -> AdaptiveChargebackReservation:
        return AdaptiveChargebackReservation(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            retries=self.retries,
            feature_name=self.feature_name,
            batch_size=self.batch_size,
            partition=self.partition,
            amount=self.amount,
            approved=self.approved,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_chargeback_reservation(code: str, label: str) -> AdaptiveChargebackReservation:
    """Starts a adaptive chargeback reservation in status new."""
    return AdaptiveChargebackReservation(
        code=code,
        label=label,
        attempts=0,
        retries=0,
        feature_name="",
        batch_size=0,
        partition="",
        amount=0.0,
        approved=False,
        expires_at=0,
        status=AdaptiveChargebackReservationStatus.NEW,
    )


class AdaptiveChargebackReservationAdjuster(Protocol):
    """One step of the adaptive chargeback reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveChargebackReservation, value: float) -> float: ...


@dataclass
class AdaptiveChargebackReservationBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: AdaptiveChargebackReservation, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CapAdaptiveChargebackReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveChargebackReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveChargebackReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveChargebackReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelAdaptiveChargebackReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveChargebackReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveChargebackReservationEngine:
    """Runs the adaptive chargeback reservation steps in order and keeps a trace of each."""

    steps: list[AdaptiveChargebackReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveChargebackReservation) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveChargebackReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_chargeback_reservation_engine(flags: Registry) -> AdaptiveChargebackReservationEngine:
    return AdaptiveChargebackReservationEngine(
        steps=[AdaptiveChargebackReservationBatchSizeOffsetAdjuster(weight=1.32), CapAdaptiveChargebackReservationAdjuster(cap=13149.0), FlaggedAdaptiveChargebackReservationAdjuster(flags=flags, flag="adaptive-chargeback-reservation-strict", percent=3.4), LabelAdaptiveChargebackReservationAdjuster(factors={"west": 1.07, "south": 1.19, "retail": 1.22})],
        trace=[],
        floor=1.1,
        ceiling=71714.7,
    )


@dataclass
class AdaptiveChargebackReservationView:
    """How screens and exports show a adaptive chargeback reservation."""

    code_text: str
    label: str
    attempts_text: str
    retries: str
    feature_name_text: str
    batch_size: str
    partition: str
    amount: str
    approved_text: str
    expires_at: str
    status_label: str


def to_adaptive_chargeback_reservation_view(
    item: AdaptiveChargebackReservation,
) -> AdaptiveChargebackReservationView:
    return AdaptiveChargebackReservationView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 64),
        attempts_text=str(item.attempts),
        retries=str(item.retries),
        feature_name_text=item.feature_name,
        batch_size=str(item.batch_size),
        partition=item.partition,
        amount=format(item.amount, ".2f"),
        approved_text=f"{item.approved}",
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_chargeback_reservation_views(
    items: list[AdaptiveChargebackReservation],
) -> list[AdaptiveChargebackReservationView]:
    views: list[AdaptiveChargebackReservationView] = []
    for item in items:
        views.append(to_adaptive_chargeback_reservation_view(item))
    return views


def sum_adaptive_chargeback_reservation_view(view: AdaptiveChargebackReservationView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_retries = int(view.retries)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_attempts) + float(parsed_retries) + float(parsed_batch_size)


@dataclass
class AdaptiveChargebackReservationReport:
    """Totals of adaptive chargeback reservations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_adaptive_chargeback_reservation_report(
    title: str,
    items: list[AdaptiveChargebackReservation],
    clock: Clock,
) -> AdaptiveChargebackReservationReport:
    groups: dict[str, list[AdaptiveChargebackReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveChargebackReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return AdaptiveChargebackReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_chargeback_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95610.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95610.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_chargeback_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_adaptive_chargeback_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
