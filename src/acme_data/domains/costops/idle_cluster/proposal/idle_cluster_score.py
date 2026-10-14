"""Idle cluster scores: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterScoreStatus(StrEnum):
    """Where a idle cluster score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IdleClusterScore:
    """A idle cluster score as the idle cluster team keeps it."""

    code: str
    title: str
    external_ref: str
    source: str
    expires_at: int
    revision: int
    threshold: float
    status: IdleClusterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterScoreStatus) -> bool:
        match self.status:
            case IdleClusterScoreStatus.NEW:
                match next_:
                    case IdleClusterScoreStatus.FAILED:
                        return True
                return False
            case IdleClusterScoreStatus.QUEUED:
                match next_:
                    case IdleClusterScoreStatus.DONE:
                        return True
                return False
            case IdleClusterScoreStatus.RUNNING:
                match next_:
                    case IdleClusterScoreStatus.DONE:
                        return True
                return False
            case IdleClusterScoreStatus.DONE:
                return next_ == IdleClusterScoreStatus.FAILED
        return False

    def move_to(self, next_: IdleClusterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(float(self.revision) + self.threshold, 2)

    def copy(self) -> IdleClusterScore:
        return IdleClusterScore(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            source=self.source,
            expires_at=self.expires_at,
            revision=self.revision,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_idle_cluster_score(code: str, title: str) -> IdleClusterScore:
    """Starts a idle cluster score in status new."""
    return IdleClusterScore(
        code=code,
        title=title,
        external_ref="",
        source="",
        expires_at=0,
        revision=0,
        threshold=0.0,
        status=IdleClusterScoreStatus.NEW,
    )


class IdleClusterScoreStep(Protocol):
    """One step of the idle cluster score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterScore, value: float) -> float: ...


@dataclass
class IdleClusterScoreRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: IdleClusterScore, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentIdleClusterScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIdleClusterScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredIdleClusterScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterScoreEngine:
    """Runs the idle cluster score steps in order and keeps a trace of each."""

    steps: list[IdleClusterScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterScore) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[IdleClusterScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_score_engine() -> IdleClusterScoreEngine:
    return IdleClusterScoreEngine(
        steps=[IdleClusterScoreRevisionOffsetAdjuster(weight=0.16), PercentIdleClusterScoreAdjuster(percent=9.7), RoundingIdleClusterScoreAdjuster(step=0.1), TieredIdleClusterScoreAdjuster(bounds=[6662.0, 7157.0], rates=[1.05, 1.11])],
        trace=[],
        floor=0.3,
        ceiling=93682.1,
    )


@dataclass
class IdleClusterScoreView:
    """How screens and exports show a idle cluster score."""

    code_text: str
    title_text: str
    external_ref: str
    source: str
    expires_at: str
    revision: str
    threshold: str
    status_label: str


def to_idle_cluster_score_view(item: IdleClusterScore) -> IdleClusterScoreView:
    return IdleClusterScoreView(
        code_text=item.code,
        title_text=item.title,
        external_ref=item.external_ref,
        source=item.source,
        expires_at=str(item.expires_at),
        revision=str(item.revision),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_score_views(items: list[IdleClusterScore]) -> list[IdleClusterScoreView]:
    views: list[IdleClusterScoreView] = []
    for item in items:
        views.append(to_idle_cluster_score_view(item))
    return views


def sum_idle_cluster_score_view(view: IdleClusterScoreView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_revision = int(view.revision)
    parsed_threshold = float(view.threshold)
    return float(parsed_expires_at) + float(parsed_revision) + parsed_threshold


@dataclass
class IdleClusterScoreReport:
    """Totals of idle cluster scores by source."""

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


def build_idle_cluster_score_report(
    title: str,
    items: list[IdleClusterScore],
    clock: Clock,
) -> IdleClusterScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_idle_cluster_score(score: float) -> str:
    """Names the band a idle cluster score score falls in."""
    if score < 37.9:
        return "high"
    if score < 39.9:
        return "medium"
    if score < 68.2:
        return "ok"
    return "critical"


def merge_idle_cluster_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
