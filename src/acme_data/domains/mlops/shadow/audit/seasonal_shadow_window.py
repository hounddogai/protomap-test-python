"""Seasonal shadow windows: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalShadowWindowStatus(StrEnum):
    """Where a seasonal shadow window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalShadowWindow:
    """A seasonal shadow window as the shadow team keeps it."""

    code: str
    name: str
    schema_version: int
    approved: bool
    priority: int
    quantity: int
    attributes: dict[str, str]
    maximum: float
    phone: str
    region: str
    capacity: int
    status: SeasonalShadowWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalShadowWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalShadowWindowStatus) -> bool:
        match self.status:
            case SeasonalShadowWindowStatus.NEW:
                return next_ == SeasonalShadowWindowStatus.QUEUED or next_ == SeasonalShadowWindowStatus.DONE
            case SeasonalShadowWindowStatus.QUEUED:
                match next_:
                    case SeasonalShadowWindowStatus.DONE:
                        return True
                return False
            case SeasonalShadowWindowStatus.RUNNING:
                return next_ == SeasonalShadowWindowStatus.DONE
            case SeasonalShadowWindowStatus.DONE:
                match next_:
                    case SeasonalShadowWindowStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalShadowWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal shadow window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'seasonal shadow window'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(self.maximum + float(self.priority), 2)

    def copy(self) -> SeasonalShadowWindow:
        return SeasonalShadowWindow(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            approved=self.approved,
            priority=self.priority,
            quantity=self.quantity,
            attributes=self.attributes,
            maximum=self.maximum,
            phone=self.phone,
            region=self.region,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_shadow_window(code: str, name: str) -> SeasonalShadowWindow:
    """Starts a seasonal shadow window in status new."""
    return SeasonalShadowWindow(
        code=code,
        name=name,
        schema_version=0,
        approved=False,
        priority=0,
        quantity=0,
        attributes={},
        maximum=0.0,
        phone="",
        region="",
        capacity=0,
        status=SeasonalShadowWindowStatus.NEW,
    )


class SeasonalShadowWindowStep(Protocol):
    """One step of the seasonal shadow window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalShadowWindow, value: float) -> float: ...


@dataclass
class PercentSeasonalShadowWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalShadowWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalShadowWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalShadowWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSeasonalShadowWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalShadowWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalShadowWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalShadowWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalShadowWindowEngine:
    """Runs the seasonal shadow window steps in order and keeps a trace of each."""

    steps: list[SeasonalShadowWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalShadowWindow) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalShadowWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_shadow_window_engine(flags: Registry) -> SeasonalShadowWindowEngine:
    return SeasonalShadowWindowEngine(
        steps=[PercentSeasonalShadowWindowAdjuster(percent=16.2), RoundingSeasonalShadowWindowAdjuster(step=1.0), FlaggedSeasonalShadowWindowAdjuster(flags=flags, flag="seasonal-shadow-window-seasonal", percent=-3.3), MinimumSeasonalShadowWindowAdjuster(minimum=25.8)],
        trace=[],
        floor=1.9,
        ceiling=78364.4,
    )


@dataclass
class SeasonalShadowWindowReport:
    """Totals of seasonal shadow windows by region."""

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


def build_seasonal_shadow_window_report(
    title: str,
    items: list[SeasonalShadowWindow],
    clock: Clock,
) -> SeasonalShadowWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalShadowWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_seasonal_shadow_window_code(code: str) -> str:
    """Puts a seasonal shadow window code in its canonical SSW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSW-"):
        return clean
    return f"SSW-{clean.replace(' ', '-')}"


def merge_seasonal_shadow_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
