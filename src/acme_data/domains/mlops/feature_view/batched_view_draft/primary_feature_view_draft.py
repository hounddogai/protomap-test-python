"""Primary feature view drafts: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryFeatureViewDraftStatus(StrEnum):
    """Where a primary feature view draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryFeatureViewDraft:
    """The record of a primary feature view draft and its current status."""

    code: str
    label: str
    source: str
    attributes: dict[str, str]
    region: str
    quantity: int
    status: PrimaryFeatureViewDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryFeatureViewDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryFeatureViewDraftStatus) -> bool:
        match self.status:
            case PrimaryFeatureViewDraftStatus.IDLE:
                match next_:
                    case PrimaryFeatureViewDraftStatus.DRAINING:
                        return True
                return False
            case PrimaryFeatureViewDraftStatus.WARMING:
                match next_:
                    case PrimaryFeatureViewDraftStatus.READY:
                        return True
                return False
            case PrimaryFeatureViewDraftStatus.READY:
                match next_:
                    case PrimaryFeatureViewDraftStatus.DRAINING | PrimaryFeatureViewDraftStatus.STOPPED:
                        return True
                return False
            case PrimaryFeatureViewDraftStatus.DRAINING:
                return next_ == PrimaryFeatureViewDraftStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryFeatureViewDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary feature view draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> PrimaryFeatureViewDraft:
        return PrimaryFeatureViewDraft(
            code=self.code,
            label=self.label,
            source=self.source,
            attributes=self.attributes,
            region=self.region,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_feature_view_draft(code: str, label: str) -> PrimaryFeatureViewDraft:
    """Starts a primary feature view draft in status idle."""
    return PrimaryFeatureViewDraft(
        code=code,
        label=label,
        source="",
        attributes={},
        region="",
        quantity=0,
        status=PrimaryFeatureViewDraftStatus.IDLE,
    )


class PrimaryFeatureViewDraftModifier(Protocol):
    """One step of the primary feature view draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryFeatureViewDraft, value: float) -> float: ...


@dataclass
class MinimumPrimaryFeatureViewDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryFeatureViewDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPrimaryFeatureViewDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryFeatureViewDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryFeatureViewDraftQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: PrimaryFeatureViewDraft, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapPrimaryFeatureViewDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryFeatureViewDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryFeatureViewDraftEngine:
    """Runs the primary feature view draft steps in order and keeps a trace of each."""

    steps: list[PrimaryFeatureViewDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryFeatureViewDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryFeatureViewDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_feature_view_draft_engine(flags: Registry) -> PrimaryFeatureViewDraftEngine:
    return PrimaryFeatureViewDraftEngine(
        steps=[MinimumPrimaryFeatureViewDraftAdjuster(minimum=28.3), FlaggedPrimaryFeatureViewDraftAdjuster(flags=flags, flag="primary-feature-view-draft-weighted", percent=-6.7), PrimaryFeatureViewDraftQuantityOffsetAdjuster(weight=0.11), CapPrimaryFeatureViewDraftAdjuster(cap=40672.0)],
        trace=[],
        floor=0.9,
        ceiling=50126.6,
    )


@dataclass
class PrimaryFeatureViewDraftReport:
    """Totals of primary feature view drafts by source."""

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


def build_primary_feature_view_draft_report(
    title: str,
    items: list[PrimaryFeatureViewDraft],
    clock: Clock,
) -> PrimaryFeatureViewDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryFeatureViewDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_feature_view_draft(score: float) -> str:
    """Names the band a primary feature view draft score falls in."""
    if score < 7.0:
        return "watch"
    if score < 52.2:
        return "minimal"
    if score < 99.7:
        return "low"
    return "critical"


def primary_feature_view_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_primary_feature_view_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_feature_view_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
