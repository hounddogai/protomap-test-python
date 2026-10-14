"""Batched cell run exceptions: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.review.export_review import ExportReview
from acme_data.domains.notebooks.export_item.review.primary_export_template import (
    normalize_primary_export_template_code,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedCellRunExceptionStatus(StrEnum):
    """Where a batched cell run exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedCellRunException:
    """A batched cell run exception as the cell run team keeps it."""

    code: str
    title: str
    archived: bool
    owner_team: str
    name: str
    reviewer: str
    quantity: int
    status: BatchedCellRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCellRunExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedCellRunExceptionStatus) -> bool:
        match self.status:
            case BatchedCellRunExceptionStatus.NEW:
                return next_ == BatchedCellRunExceptionStatus.RUNNING
            case BatchedCellRunExceptionStatus.QUEUED:
                match next_:
                    case BatchedCellRunExceptionStatus.FAILED:
                        return True
                return False
            case BatchedCellRunExceptionStatus.RUNNING:
                return next_ == BatchedCellRunExceptionStatus.DONE or next_ == BatchedCellRunExceptionStatus.FAILED
            case BatchedCellRunExceptionStatus.DONE:
                match next_:
                    case BatchedCellRunExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedCellRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cell run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched cell run exception'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> BatchedCellRunException:
        return BatchedCellRunException(
            code=self.code,
            title=self.title,
            archived=self.archived,
            owner_team=self.owner_team,
            name=self.name,
            reviewer=self.reviewer,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_cell_run_exception(code: str, title: str) -> BatchedCellRunException:
    """Starts a batched cell run exception in status new."""
    return BatchedCellRunException(
        code=code,
        title=title,
        archived=False,
        owner_team="",
        name="",
        reviewer="",
        quantity=0,
        status=BatchedCellRunExceptionStatus.NEW,
    )


class BatchedCellRunExceptionStep(Protocol):
    """One step of the batched cell run exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCellRunException, value: float) -> float: ...


@dataclass
class FlaggedBatchedCellRunExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedCellRunException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBatchedCellRunExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedCellRunException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedCellRunExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedCellRunException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamBatchedCellRunExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BatchedCellRunException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedCellRunExceptionEngine:
    """Runs the batched cell run exception steps in order and keeps a trace of each."""

    steps: list[BatchedCellRunExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedCellRunException) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCellRunException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_cell_run_exception_engine(flags: Registry) -> BatchedCellRunExceptionEngine:
    return BatchedCellRunExceptionEngine(
        steps=[FlaggedBatchedCellRunExceptionAdjuster(flags=flags, flag="batched-cell-run-exception-legacy", percent=5.5), PercentBatchedCellRunExceptionAdjuster(percent=-20.4), CapBatchedCellRunExceptionAdjuster(cap=45359.0), OwnerTeamBatchedCellRunExceptionAdjuster(factors={"north": 1.14, "central": 0.9})],
        trace=[],
        floor=1.8,
        ceiling=3056.5,
    )


def batched_cell_run_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def batched_cell_run_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_batched_cell_run_exception_code(code: str) -> str:
    """Puts a batched cell run exception code in its canonical BCRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCRE-"):
        return clean
    return f"BCRE-{clean.replace(' ', '-')}"


def summarize_export_reviews_for_exception(items: list[ExportReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_batched_cell_run_exceptions_from_review(items: list[ExportReview]) -> list[BatchedCellRunException]:
    out: list[BatchedCellRunException] = []
    for item in items:
        derived = new_batched_cell_run_exception(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_batched_cell_run_exception(item: BatchedCellRunException) -> str:
    return normalize_primary_export_template_code(item.code)
