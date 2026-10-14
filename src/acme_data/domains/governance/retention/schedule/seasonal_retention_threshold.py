"""Seasonal retention thresholds: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalRetentionThresholdStatus(StrEnum):
    """Where a seasonal retention threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalRetentionThreshold:
    """The record of a seasonal retention threshold and its current status."""

    code: str
    title: str
    visible: bool
    schema_version: int
    minimum: float
    owner_team: str
    column: str
    model_id: str
    pinned: bool
    status: SeasonalRetentionThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalRetentionThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalRetentionThresholdStatus) -> bool:
        match self.status:
            case SeasonalRetentionThresholdStatus.CREATED:
                return next_ == SeasonalRetentionThresholdStatus.VALIDATED
            case SeasonalRetentionThresholdStatus.VALIDATED:
                match next_:
                    case SeasonalRetentionThresholdStatus.PUBLISHED | SeasonalRetentionThresholdStatus.RETIRED:
                        return True
                return False
            case SeasonalRetentionThresholdStatus.PUBLISHED:
                return next_ == SeasonalRetentionThresholdStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalRetentionThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal retention threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_value(self) -> float:
        return round(float(self.schema_version) * self.minimum, 2)

    def copy(self) -> SeasonalRetentionThreshold:
        return SeasonalRetentionThreshold(
            code=self.code,
            title=self.title,
            visible=self.visible,
            schema_version=self.schema_version,
            minimum=self.minimum,
            owner_team=self.owner_team,
            column=self.column,
            model_id=self.model_id,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_retention_threshold(code: str, title: str) -> SeasonalRetentionThreshold:
    """Starts a seasonal retention threshold in status created."""
    return SeasonalRetentionThreshold(
        code=code,
        title=title,
        visible=False,
        schema_version=0,
        minimum=0.0,
        owner_team="",
        column="",
        model_id="",
        pinned=False,
        status=SeasonalRetentionThresholdStatus.CREATED,
    )


class SeasonalRetentionThresholdModifier(Protocol):
    """One step of the seasonal retention threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalRetentionThreshold, value: float) -> float: ...


@dataclass
class CapSeasonalRetentionThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalRetentionThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSeasonalRetentionThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalRetentionThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalRetentionThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalRetentionThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalRetentionThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalRetentionThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamSeasonalRetentionThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: SeasonalRetentionThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSeasonalRetentionThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalRetentionThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalRetentionThresholdEngine:
    """Runs the seasonal retention threshold steps in order and keeps a trace of each."""

    steps: list[SeasonalRetentionThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalRetentionThreshold) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[SeasonalRetentionThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_retention_threshold_engine() -> SeasonalRetentionThresholdEngine:
    return SeasonalRetentionThresholdEngine(
        steps=[CapSeasonalRetentionThresholdAdjuster(cap=47209.0), MinimumSeasonalRetentionThresholdAdjuster(minimum=29.6), TieredSeasonalRetentionThresholdAdjuster(bounds=[669.0, 2646.0, 3456.0, 7619.0], rates=[1.0, 0.82, 1.06, 0.85]), PercentSeasonalRetentionThresholdAdjuster(percent=-2.2), OwnerTeamSeasonalRetentionThresholdAdjuster(factors={"central": 0.77}), RoundingSeasonalRetentionThresholdAdjuster(step=0.05)],
        trace=[],
        floor=0.8,
        ceiling=48166.8,
    )


@dataclass
class SeasonalRetentionThresholdView:
    """How screens and exports show a seasonal retention threshold."""

    code: str
    title: str
    visible_text: str
    schema_version: str
    minimum: str
    owner_team_text: str
    column: str
    model_id_text: str
    pinned: str
    status_label: str


def to_seasonal_retention_threshold_view(item: SeasonalRetentionThreshold) -> SeasonalRetentionThresholdView:
    return SeasonalRetentionThresholdView(
        code=item.code,
        title=item.title,
        visible_text=f"{item.visible}",
        schema_version=str(item.schema_version),
        minimum=format(item.minimum, ".2f"),
        owner_team_text=item.owner_team,
        column=item.column,
        model_id_text=item.model_id,
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_retention_threshold_views(
    items: list[SeasonalRetentionThreshold],
) -> list[SeasonalRetentionThresholdView]:
    views: list[SeasonalRetentionThresholdView] = []
    for item in items:
        views.append(to_seasonal_retention_threshold_view(item))
    return views


def sum_seasonal_retention_threshold_view(view: SeasonalRetentionThresholdView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_minimum = float(view.minimum)
    return float(parsed_schema_version) + parsed_minimum


@dataclass
class SeasonalRetentionThresholdReport:
    """Totals of seasonal retention thresholds by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_seasonal_retention_threshold_report(
    title: str,
    items: list[SeasonalRetentionThreshold],
    clock: Clock,
) -> SeasonalRetentionThresholdReport:
    groups: dict[str, list[SeasonalRetentionThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalRetentionThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return SeasonalRetentionThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_seasonal_retention_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-retention-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_retention_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_seasonal_retention_threshold(score: float) -> str:
    """Names the band a seasonal retention threshold score falls in."""
    if score < 53.2:
        return "low"
    if score < 81.6:
        return "watch"
    if score < 86.5:
        return "minimal"
    return "critical"


def normalize_seasonal_retention_threshold_code(code: str) -> str:
    """Puts a seasonal retention threshold code in its canonical SRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRT-"):
        return clean
    return f"SRT-{clean.replace(' ', '-')}"
