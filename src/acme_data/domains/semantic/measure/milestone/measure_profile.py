"""Measure profiles: the record, its calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureProfileStatus(StrEnum):
    """Where a measure profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MeasureProfile:
    """The record of a measure profile and its current status."""

    code: str
    title: str
    bytes_scanned: int
    threshold: float
    ends_at: int
    description: str
    freshness_hours: int
    tags: list[str]
    version: int
    status: MeasureProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MeasureProfileStatus) -> bool:
        match self.status:
            case MeasureProfileStatus.OPEN:
                match next_:
                    case MeasureProfileStatus.RESOLVED | MeasureProfileStatus.REOPENED:
                        return True
                return False
            case MeasureProfileStatus.IN_REVIEW:
                return next_ == MeasureProfileStatus.REOPENED or next_ == MeasureProfileStatus.ARCHIVED
            case MeasureProfileStatus.RESOLVED:
                match next_:
                    case MeasureProfileStatus.ARCHIVED:
                        return True
                return False
            case MeasureProfileStatus.REOPENED:
                return next_ == MeasureProfileStatus.ARCHIVED
        return False

    def move_to(self, next_: MeasureProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.ends_at) + float(self.bytes_scanned), 2)

    def copy(self) -> MeasureProfile:
        return MeasureProfile(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            threshold=self.threshold,
            ends_at=self.ends_at,
            description=self.description,
            freshness_hours=self.freshness_hours,
            tags=self.tags,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_measure_profile(code: str, title: str) -> MeasureProfile:
    """Starts a measure profile in status open."""
    return MeasureProfile(
        code=code,
        title=title,
        bytes_scanned=0,
        threshold=0.0,
        ends_at=0,
        description="",
        freshness_hours=0,
        tags=[],
        version=0,
        status=MeasureProfileStatus.OPEN,
    )


class MeasureProfileStep(Protocol):
    """One step of the measure profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureProfile, value: float) -> float: ...


@dataclass
class FlaggedMeasureProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleMeasureProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MeasureProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMeasureProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MeasureProfileEngine:
    """Runs the measure profile steps in order and keeps a trace of each."""

    steps: list[MeasureProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MeasureProfile) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[MeasureProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_measure_profile_engine(flags: Registry) -> MeasureProfileEngine:
    return MeasureProfileEngine(
        steps=[FlaggedMeasureProfileAdjuster(flags=flags, flag="measure-profile-fallback", percent=-4.6), TitleMeasureProfileAdjuster(factors={"north": 1.19}), TieredMeasureProfileAdjuster(bounds=[3875.0, 9862.0], rates=[1.07, 0.84])],
        trace=[],
        floor=4.0,
        ceiling=92990.4,
    )


@dataclass
class MeasureProfileReport:
    """Totals of measure profiles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_measure_profile_report(title: str, items: list[MeasureProfile], clock: Clock) -> MeasureProfileReport:
    groups: dict[str, list[MeasureProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MeasureProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return MeasureProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def measure_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def measure_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88597.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88597.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_measure_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
