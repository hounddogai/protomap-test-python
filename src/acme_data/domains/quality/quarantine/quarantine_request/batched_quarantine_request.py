"""Batched quarantine requests: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.preference.default_profile_exception import (
    DefaultProfileException,
    default_profile_exception_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedQuarantineRequestStatus(StrEnum):
    """Where a batched quarantine request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedQuarantineRequest:
    """A batched quarantine request. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    notes: str
    active: bool
    retries: int
    floor_value: float
    status: BatchedQuarantineRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQuarantineRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedQuarantineRequestStatus) -> bool:
        match self.status:
            case BatchedQuarantineRequestStatus.PLANNED:
                match next_:
                    case BatchedQuarantineRequestStatus.IN_PROGRESS | BatchedQuarantineRequestStatus.CANCELLED:
                        return True
                return False
            case BatchedQuarantineRequestStatus.SCHEDULED:
                return next_ == BatchedQuarantineRequestStatus.CANCELLED
            case BatchedQuarantineRequestStatus.IN_PROGRESS:
                return next_ == BatchedQuarantineRequestStatus.CANCELLED
            case BatchedQuarantineRequestStatus.COMPLETED:
                return next_ == BatchedQuarantineRequestStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedQuarantineRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched quarantine request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched quarantine request'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.retries) + self.margin, 2)

    def copy(self) -> BatchedQuarantineRequest:
        return BatchedQuarantineRequest(
            code=self.code,
            name=self.name,
            margin=self.margin,
            notes=self.notes,
            active=self.active,
            retries=self.retries,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_quarantine_request(code: str, name: str) -> BatchedQuarantineRequest:
    """Starts a batched quarantine request in status planned."""
    return BatchedQuarantineRequest(
        code=code,
        name=name,
        margin=0.0,
        notes="",
        active=False,
        retries=0,
        floor_value=0.0,
        status=BatchedQuarantineRequestStatus.PLANNED,
    )


class BatchedQuarantineRequestAdjuster(Protocol):
    """One step of the batched quarantine request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQuarantineRequest, value: float) -> float: ...


@dataclass
class CapBatchedQuarantineRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedQuarantineRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedQuarantineRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedQuarantineRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameBatchedQuarantineRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedQuarantineRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedQuarantineRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQuarantineRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedQuarantineRequestEngine:
    """Runs the batched quarantine request steps in order and keeps a trace of each."""

    steps: list[BatchedQuarantineRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedQuarantineRequest) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[BatchedQuarantineRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_quarantine_request_engine(flags: Registry) -> BatchedQuarantineRequestEngine:
    return BatchedQuarantineRequestEngine(
        steps=[CapBatchedQuarantineRequestAdjuster(cap=5811.0), TieredBatchedQuarantineRequestAdjuster(bounds=[3426.0, 7284.0], rates=[1.2, 1.14]), NameBatchedQuarantineRequestAdjuster(factors={"retail": 0.71}), FlaggedBatchedQuarantineRequestAdjuster(flags=flags, flag="batched-quarantine-request-lenient", percent=9.7)],
        trace=[],
        floor=4.4,
        ceiling=29586.9,
    )


@dataclass
class BatchedQuarantineRequestView:
    """How screens and exports show a batched quarantine request."""

    code: str
    name_text: str
    margin_text: str
    notes: str
    active: str
    retries_text: str
    floor_value_text: str
    status_label: str


def to_batched_quarantine_request_view(item: BatchedQuarantineRequest) -> BatchedQuarantineRequestView:
    return BatchedQuarantineRequestView(
        code=item.code,
        name_text=item.name,
        margin_text=format(item.margin, ".2f"),
        notes=truncate(item.notes, 64),
        active=f"{item.active}",
        retries_text=str(item.retries),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_quarantine_request_views(
    items: list[BatchedQuarantineRequest],
) -> list[BatchedQuarantineRequestView]:
    views: list[BatchedQuarantineRequestView] = []
    for item in items:
        views.append(to_batched_quarantine_request_view(item))
    return views


def sum_batched_quarantine_request_view(view: BatchedQuarantineRequestView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_retries = int(view.retries_text)
    parsed_floor_value = float(view.floor_value_text)
    return parsed_margin + float(parsed_retries) + parsed_floor_value


@dataclass
class BatchedQuarantineRequestReport:
    """Totals of batched quarantine requests by name."""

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


def build_batched_quarantine_request_report(
    title: str,
    items: list[BatchedQuarantineRequest],
    clock: Clock,
) -> BatchedQuarantineRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return BatchedQuarantineRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_quarantine_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76984.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76984.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_quarantine_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def batched_quarantine_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_quarantine_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-quarantine-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_profile_exceptions_for_request(items: list[DefaultProfileException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_quarantine_requests_from_exception(
    items: list[DefaultProfileException],
) -> list[BatchedQuarantineRequest]:
    out: list[BatchedQuarantineRequest] = []
    for item in items:
        derived = new_batched_quarantine_request(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_batched_quarantine_request(item: BatchedQuarantineRequest) -> float:
    return default_profile_exception_weight(5, True)
