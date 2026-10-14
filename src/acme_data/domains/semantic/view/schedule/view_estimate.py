"""View estimates: the record, its calculation, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.agreement.cache_entry_agreement import CacheEntryAgreement
from acme_data.domains.semantic.cache_entry.agreement.seasonal_cache_entry_exception import (
    seasonal_cache_entry_exception_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewEstimateStatus(StrEnum):
    """Where a view estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewEstimate:
    """One view estimate, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    sample_rate: float
    row_count: int
    source: str
    status: ViewEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewEstimateStatus) -> bool:
        match self.status:
            case ViewEstimateStatus.PROPOSED:
                return next_ == ViewEstimateStatus.APPROVED or next_ == ViewEstimateStatus.REJECTED
            case ViewEstimateStatus.APPROVED:
                return next_ == ViewEstimateStatus.REJECTED or next_ == ViewEstimateStatus.WITHDRAWN
            case ViewEstimateStatus.REJECTED:
                match next_:
                    case ViewEstimateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ViewEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(self.sample_rate * float(self.row_count), 2)

    def copy(self) -> ViewEstimate:
        return ViewEstimate(
            code=self.code,
            title=self.title,
            revision=self.revision,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_view_estimate(code: str, title: str) -> ViewEstimate:
    """Starts a view estimate in status proposed."""
    return ViewEstimate(
        code=code,
        title=title,
        revision=0,
        sample_rate=0.0,
        row_count=0,
        source="",
        status=ViewEstimateStatus.PROPOSED,
    )


class ViewEstimateStep(Protocol):
    """One step of the view estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewEstimate, value: float) -> float: ...


@dataclass
class MinimumViewEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingViewEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceViewEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ViewEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ViewEstimateSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ViewEstimate, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapViewEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedViewEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ViewEstimateEngine:
    """Runs the view estimate steps in order and keeps a trace of each."""

    steps: list[ViewEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewEstimate) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_estimate_engine(flags: Registry) -> ViewEstimateEngine:
    return ViewEstimateEngine(
        steps=[MinimumViewEstimateAdjuster(minimum=22.4), RoundingViewEstimateAdjuster(step=1.0), SourceViewEstimateAdjuster(factors={"online": 0.75, "south": 0.95}), ViewEstimateSampleRateOffsetAdjuster(weight=1.69), CapViewEstimateAdjuster(cap=7554.0), FlaggedViewEstimateAdjuster(flags=flags, flag="view-estimate-strict", percent=8.2)],
        trace=[],
        floor=2.5,
        ceiling=43833.5,
    )


@dataclass
class ViewEstimateView:
    """How screens and exports show a view estimate."""

    code: str
    title: str
    revision: str
    sample_rate_text: str
    row_count: str
    source: str
    status_label: str


def to_view_estimate_view(item: ViewEstimate) -> ViewEstimateView:
    return ViewEstimateView(
        code=truncate(item.code, 80),
        title=item.title,
        revision=str(item.revision),
        sample_rate_text=format(item.sample_rate, ".2f"),
        row_count=str(item.row_count),
        source=truncate(item.source, 40),
        status_label=f"{item.status}".upper(),
    )


def to_view_estimate_views(items: list[ViewEstimate]) -> list[ViewEstimateView]:
    views: list[ViewEstimateView] = []
    for item in items:
        views.append(to_view_estimate_view(item))
    return views


def sum_view_estimate_view(view: ViewEstimateView) -> float:
    parsed_revision = int(view.revision)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_revision) + parsed_sample_rate + float(parsed_row_count)


@dataclass
class ViewEstimateReport:
    """Totals of view estimates by source."""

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


def build_view_estimate_report(title: str, items: list[ViewEstimate], clock: Clock) -> ViewEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ViewEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_view_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_cache_entry_agreements_for_estimate(items: list[CacheEntryAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_view_estimates_from_agreement(items: list[CacheEntryAgreement]) -> list[ViewEstimate]:
    out: list[ViewEstimate] = []
    for item in items:
        derived = new_view_estimate(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_view_estimate(item: ViewEstimate) -> float:
    return seasonal_cache_entry_exception_weight(5, True)
