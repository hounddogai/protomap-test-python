"""Primary variant records: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryVariantRecordStatus(StrEnum):
    """Where a primary variant record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryVariantRecord:
    """A primary variant record as the variant team keeps it."""

    code: str
    label: str
    created_at: int
    null_ratio: float
    sequence: int
    budget: float
    ends_at: int
    cost: float
    tags: list[str]
    region: str
    row_count: int
    status: PrimaryVariantRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryVariantRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryVariantRecordStatus) -> bool:
        match self.status:
            case PrimaryVariantRecordStatus.DRAFT:
                return next_ == PrimaryVariantRecordStatus.SUSPENDED
            case PrimaryVariantRecordStatus.PENDING:
                match next_:
                    case PrimaryVariantRecordStatus.SUSPENDED | PrimaryVariantRecordStatus.CLOSED:
                        return True
                return False
            case PrimaryVariantRecordStatus.ACTIVE:
                return next_ == PrimaryVariantRecordStatus.CLOSED
            case PrimaryVariantRecordStatus.SUSPENDED:
                return next_ == PrimaryVariantRecordStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryVariantRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary variant record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.cost + self.budget, 2)

    def copy(self) -> PrimaryVariantRecord:
        return PrimaryVariantRecord(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            budget=self.budget,
            ends_at=self.ends_at,
            cost=self.cost,
            tags=self.tags,
            region=self.region,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_variant_record(code: str, label: str) -> PrimaryVariantRecord:
    """Starts a primary variant record in status draft."""
    return PrimaryVariantRecord(
        code=code,
        label=label,
        created_at=0,
        null_ratio=0.0,
        sequence=0,
        budget=0.0,
        ends_at=0,
        cost=0.0,
        tags=[],
        region="",
        row_count=0,
        status=PrimaryVariantRecordStatus.DRAFT,
    )


class PrimaryVariantRecordAdjuster(Protocol):
    """One step of the primary variant record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryVariantRecord, value: float) -> float: ...


@dataclass
class PrimaryVariantRecordCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PrimaryVariantRecord, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingPrimaryVariantRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryVariantRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryVariantRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryVariantRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionPrimaryVariantRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PrimaryVariantRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryVariantRecordEngine:
    """Runs the primary variant record steps in order and keeps a trace of each."""

    steps: list[PrimaryVariantRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryVariantRecord) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryVariantRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_variant_record_engine() -> PrimaryVariantRecordEngine:
    return PrimaryVariantRecordEngine(
        steps=[PrimaryVariantRecordCreatedAtOffsetAdjuster(weight=1.14), RoundingPrimaryVariantRecordAdjuster(step=0.5), MinimumPrimaryVariantRecordAdjuster(minimum=39.9), RegionPrimaryVariantRecordAdjuster(factors={"east": 1.24, "north": 1.11, "south": 0.99})],
        trace=[],
        floor=1.2,
        ceiling=89796.6,
    )


@dataclass
class PrimaryVariantRecordView:
    """How screens and exports show a primary variant record."""

    code_text: str
    label: str
    created_at: str
    null_ratio: str
    sequence: str
    budget: str
    ends_at: str
    cost_text: str
    region_text: str
    row_count: str
    status_label: str


def to_primary_variant_record_view(item: PrimaryVariantRecord) -> PrimaryVariantRecordView:
    return PrimaryVariantRecordView(
        code_text=item.code,
        label=truncate(item.label, 80),
        created_at=str(item.created_at),
        null_ratio=format(item.null_ratio, ".2f"),
        sequence=str(item.sequence),
        budget=format(item.budget, ".2f"),
        ends_at=str(item.ends_at),
        cost_text=format(item.cost, ".2f"),
        region_text=truncate(item.region, 80),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_primary_variant_record_views(items: list[PrimaryVariantRecord]) -> list[PrimaryVariantRecordView]:
    views: list[PrimaryVariantRecordView] = []
    for item in items:
        views.append(to_primary_variant_record_view(item))
    return views


def sum_primary_variant_record_view(view: PrimaryVariantRecordView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_null_ratio = float(view.null_ratio)
    parsed_sequence = int(view.sequence)
    return float(parsed_created_at) + parsed_null_ratio + float(parsed_sequence)


@dataclass
class PrimaryVariantRecordReport:
    """Totals of primary variant records by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_primary_variant_record_report(
    title: str,
    items: list[PrimaryVariantRecord],
    clock: Clock,
) -> PrimaryVariantRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryVariantRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_variant_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20256.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20256.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_primary_variant_record(score: float) -> str:
    """Names the band a primary variant record score falls in."""
    if score < 5.0:
        return "low"
    if score < 52.4:
        return "high"
    if score < 64.9:
        return "critical"
    if score < 64.9:
        return "watch"
    return "minimal"


def primary_variant_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
