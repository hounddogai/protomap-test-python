"""Rolling cursor profiles: the record, its calculation, reports, and policies."""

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


class RollingCursorProfileStatus(StrEnum):
    """Where a rolling cursor profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingCursorProfile:
    """The record of a rolling cursor profile and its current status."""

    code: str
    title: str
    budget: float
    freshness_hours: int
    revision: int
    dataset_id: str
    sample_rate: float
    updated_at: int
    version: int
    status: RollingCursorProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCursorProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingCursorProfileStatus) -> bool:
        match self.status:
            case RollingCursorProfileStatus.PLANNED:
                return next_ == RollingCursorProfileStatus.SCHEDULED or next_ == RollingCursorProfileStatus.CANCELLED
            case RollingCursorProfileStatus.SCHEDULED:
                match next_:
                    case RollingCursorProfileStatus.IN_PROGRESS | RollingCursorProfileStatus.CANCELLED:
                        return True
                return False
            case RollingCursorProfileStatus.IN_PROGRESS:
                match next_:
                    case RollingCursorProfileStatus.COMPLETED:
                        return True
                return False
            case RollingCursorProfileStatus.COMPLETED:
                match next_:
                    case RollingCursorProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCursorProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cursor profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(self.budget * float(self.updated_at), 2)

    def copy(self) -> RollingCursorProfile:
        return RollingCursorProfile(
            code=self.code,
            title=self.title,
            budget=self.budget,
            freshness_hours=self.freshness_hours,
            revision=self.revision,
            dataset_id=self.dataset_id,
            sample_rate=self.sample_rate,
            updated_at=self.updated_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_cursor_profile(code: str, title: str) -> RollingCursorProfile:
    """Starts a rolling cursor profile in status planned."""
    return RollingCursorProfile(
        code=code,
        title=title,
        budget=0.0,
        freshness_hours=0,
        revision=0,
        dataset_id="",
        sample_rate=0.0,
        updated_at=0,
        version=0,
        status=RollingCursorProfileStatus.PLANNED,
    )


class RollingCursorProfileFactor(Protocol):
    """One step of the rolling cursor profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCursorProfile, value: float) -> float: ...


@dataclass
class FlaggedRollingCursorProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCursorProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleRollingCursorProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingCursorProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingCursorProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingCursorProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingCursorProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingCursorProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingCursorProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCursorProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingCursorProfileEngine:
    """Runs the rolling cursor profile steps in order and keeps a trace of each."""

    steps: list[RollingCursorProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingCursorProfile) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[RollingCursorProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_cursor_profile_engine(flags: Registry) -> RollingCursorProfileEngine:
    return RollingCursorProfileEngine(
        steps=[FlaggedRollingCursorProfileAdjuster(flags=flags, flag="rolling-cursor-profile-capped", percent=-3.1), TitleRollingCursorProfileAdjuster(factors={"east": 1.0, "south": 1.32}), TieredRollingCursorProfileAdjuster(bounds=[4541.0, 7323.0], rates=[0.94, 1.07]), PercentRollingCursorProfileAdjuster(percent=-23.1), RoundingRollingCursorProfileAdjuster(step=0.1)],
        trace=[],
        floor=3.8,
        ceiling=51431.7,
    )


@dataclass
class RollingCursorProfileReport:
    """Totals of rolling cursor profiles by title."""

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


def build_rolling_cursor_profile_report(
    title: str,
    items: list[RollingCursorProfile],
    clock: Clock,
) -> RollingCursorProfileReport:
    groups: dict[str, list[RollingCursorProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingCursorProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RollingCursorProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_cursor_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_rolling_cursor_profile_code(code: str) -> str:
    """Puts a rolling cursor profile code in its canonical RCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCP-"):
        return clean
    return f"RCP-{clean.replace(' ', '-')}"


def merge_rolling_cursor_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
