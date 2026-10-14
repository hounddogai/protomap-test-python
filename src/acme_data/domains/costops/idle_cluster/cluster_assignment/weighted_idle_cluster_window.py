"""Weighted idle cluster windows: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.chargeback_baseline.chargeback_budget import chargeback_budget_weight
from acme_data.domains.costops.chargeback.chargeback_baseline.global_chargeback_cycle import GlobalChargebackCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedIdleClusterWindowStatus(StrEnum):
    """Where a weighted idle cluster window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedIdleClusterWindow:
    """A weighted idle cluster window. Its code is unique within a tenant."""

    code: str
    title: str
    external_ref: str
    owner_id: str
    contact_email: str
    pinned: bool
    floor_value: float
    watermark: int
    status: WeightedIdleClusterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIdleClusterWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedIdleClusterWindowStatus) -> bool:
        match self.status:
            case WeightedIdleClusterWindowStatus.IDLE:
                return next_ == WeightedIdleClusterWindowStatus.WARMING or next_ == WeightedIdleClusterWindowStatus.DRAINING
            case WeightedIdleClusterWindowStatus.WARMING:
                return next_ == WeightedIdleClusterWindowStatus.READY or next_ == WeightedIdleClusterWindowStatus.STOPPED
            case WeightedIdleClusterWindowStatus.READY:
                return next_ == WeightedIdleClusterWindowStatus.DRAINING or next_ == WeightedIdleClusterWindowStatus.STOPPED
            case WeightedIdleClusterWindowStatus.DRAINING:
                match next_:
                    case WeightedIdleClusterWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedIdleClusterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted idle cluster window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted idle cluster window'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.floor_value + float(self.watermark), 2)

    def copy(self) -> WeightedIdleClusterWindow:
        return WeightedIdleClusterWindow(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            owner_id=self.owner_id,
            contact_email=self.contact_email,
            pinned=self.pinned,
            floor_value=self.floor_value,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_idle_cluster_window(code: str, title: str) -> WeightedIdleClusterWindow:
    """Starts a weighted idle cluster window in status idle."""
    return WeightedIdleClusterWindow(
        code=code,
        title=title,
        external_ref="",
        owner_id="",
        contact_email="",
        pinned=False,
        floor_value=0.0,
        watermark=0,
        status=WeightedIdleClusterWindowStatus.IDLE,
    )


class WeightedIdleClusterWindowRule(Protocol):
    """A rule a weighted idle cluster window must pass. Check returns its problems, or none."""

    def check(self, item: WeightedIdleClusterWindow) -> list[str]: ...


@dataclass
class WeightedIdleClusterWindowFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIdleClusterWindow) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedIdleClusterWindowPinnedGuardRule:
    limit: float

    def check(self, item: WeightedIdleClusterWindow) -> list[str]:
        if item.pinned and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while pinned"]
        return []


@dataclass
class WeightedIdleClusterWindowRequiredTitleRule:
    message: str

    def check(self, item: WeightedIdleClusterWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedIdleClusterWindowValidator:
    """Runs every rule of a weighted idle cluster window."""

    rules: list[WeightedIdleClusterWindowRule]

    def validate(self, item: WeightedIdleClusterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedIdleClusterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedIdleClusterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_idle_cluster_window_validator() -> WeightedIdleClusterWindowValidator:
    return WeightedIdleClusterWindowValidator(
        rules=[WeightedIdleClusterWindowFloorValueRangeRule(min=6.1, max=4616.1), WeightedIdleClusterWindowPinnedGuardRule(limit=4.1), WeightedIdleClusterWindowRequiredTitleRule(message="weighted idle cluster window needs an entry")],
    )


class WeightedIdleClusterWindowFactor(Protocol):
    """One step of the weighted idle cluster window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedIdleClusterWindow, value: float) -> float: ...


@dataclass
class PercentWeightedIdleClusterWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedIdleClusterWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedIdleClusterWindowFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: WeightedIdleClusterWindow, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class FlaggedWeightedIdleClusterWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedIdleClusterWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedIdleClusterWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedIdleClusterWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedIdleClusterWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedIdleClusterWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleWeightedIdleClusterWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedIdleClusterWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedIdleClusterWindowEngine:
    """Runs the weighted idle cluster window steps in order and keeps a trace of each."""

    steps: list[WeightedIdleClusterWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedIdleClusterWindow) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedIdleClusterWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_idle_cluster_window_engine(flags: Registry) -> WeightedIdleClusterWindowEngine:
    return WeightedIdleClusterWindowEngine(
        steps=[PercentWeightedIdleClusterWindowAdjuster(percent=17.9), WeightedIdleClusterWindowFloorValueOffsetAdjuster(weight=1.59), FlaggedWeightedIdleClusterWindowAdjuster(flags=flags, flag="weighted-idle-cluster-window-lenient", percent=-3.0), RoundingWeightedIdleClusterWindowAdjuster(step=0.5), MinimumWeightedIdleClusterWindowAdjuster(minimum=2.9), TitleWeightedIdleClusterWindowAdjuster(factors={"retail": 1.15, "central": 1.32, "north": 0.94})],
        trace=[],
        floor=3.3,
        ceiling=56791.1,
    )


@dataclass
class WeightedIdleClusterWindowView:
    """How screens and exports show a weighted idle cluster window."""

    code: str
    title: str
    external_ref_text: str
    owner_id_text: str
    contact_email: str
    pinned: str
    floor_value: str
    watermark_text: str
    status_label: str


def to_weighted_idle_cluster_window_view(item: WeightedIdleClusterWindow) -> WeightedIdleClusterWindowView:
    return WeightedIdleClusterWindowView(
        code=item.code,
        title=item.title,
        external_ref_text=item.external_ref,
        owner_id_text=item.owner_id,
        contact_email=item.contact_email,
        pinned=f"{item.pinned}",
        floor_value=format(item.floor_value, ".2f"),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_idle_cluster_window_views(
    items: list[WeightedIdleClusterWindow],
) -> list[WeightedIdleClusterWindowView]:
    views: list[WeightedIdleClusterWindowView] = []
    for item in items:
        views.append(to_weighted_idle_cluster_window_view(item))
    return views


def sum_weighted_idle_cluster_window_view(view: WeightedIdleClusterWindowView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_watermark = int(view.watermark_text)
    return parsed_floor_value + float(parsed_watermark)


@dataclass
class WeightedIdleClusterWindowReport:
    """Totals of weighted idle cluster windows by title."""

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


def build_weighted_idle_cluster_window_report(
    title: str,
    items: list[WeightedIdleClusterWindow],
    clock: Clock,
) -> WeightedIdleClusterWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedIdleClusterWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_idle_cluster_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def weighted_idle_cluster_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_weighted_idle_cluster_window_code(code: str) -> str:
    """Puts a weighted idle cluster window code in its canonical WICW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WICW-"):
        return clean
    return f"WICW-{clean.replace(' ', '-')}"


def summarize_global_chargeback_cycles_for_window(items: list[GlobalChargebackCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_idle_cluster_windows_from_cycle(
    items: list[GlobalChargebackCycle],
) -> list[WeightedIdleClusterWindow]:
    out: list[WeightedIdleClusterWindow] = []
    for item in items:
        derived = new_weighted_idle_cluster_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_weighted_idle_cluster_window(item: WeightedIdleClusterWindow) -> float:
    return chargeback_budget_weight(1, True)
