"""Seasonal feature view snapshots: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.variance.regional_rollback_variance import classify_regional_rollback_variance
from acme_data.domains.mlops.rollback.variance.rollback_threshold import RollbackThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalFeatureViewSnapshotStatus(StrEnum):
    """Where a seasonal feature view snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalFeatureViewSnapshot:
    """The record of a seasonal feature view snapshot and its current status."""

    code: str
    name: str
    window_days: int
    discount: float
    null_ratio: float
    currency: str
    retries: int
    status: SeasonalFeatureViewSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalFeatureViewSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalFeatureViewSnapshotStatus) -> bool:
        match self.status:
            case SeasonalFeatureViewSnapshotStatus.IDLE:
                return next_ == SeasonalFeatureViewSnapshotStatus.READY or next_ == SeasonalFeatureViewSnapshotStatus.STOPPED
            case SeasonalFeatureViewSnapshotStatus.WARMING:
                return next_ == SeasonalFeatureViewSnapshotStatus.DRAINING or next_ == SeasonalFeatureViewSnapshotStatus.STOPPED
            case SeasonalFeatureViewSnapshotStatus.READY:
                match next_:
                    case SeasonalFeatureViewSnapshotStatus.DRAINING | SeasonalFeatureViewSnapshotStatus.STOPPED:
                        return True
                return False
            case SeasonalFeatureViewSnapshotStatus.DRAINING:
                match next_:
                    case SeasonalFeatureViewSnapshotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalFeatureViewSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal feature view snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.retries) + self.discount, 2)

    def copy(self) -> SeasonalFeatureViewSnapshot:
        return SeasonalFeatureViewSnapshot(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            discount=self.discount,
            null_ratio=self.null_ratio,
            currency=self.currency,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_feature_view_snapshot(code: str, name: str) -> SeasonalFeatureViewSnapshot:
    """Starts a seasonal feature view snapshot in status idle."""
    return SeasonalFeatureViewSnapshot(
        code=code,
        name=name,
        window_days=0,
        discount=0.0,
        null_ratio=0.0,
        currency="",
        retries=0,
        status=SeasonalFeatureViewSnapshotStatus.IDLE,
    )


class SeasonalFeatureViewSnapshotRule(Protocol):
    """A rule a seasonal feature view snapshot must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalFeatureViewSnapshot) -> list[str]: ...


@dataclass
class SeasonalFeatureViewSnapshotRequiredNameRule:
    message: str

    def check(self, item: SeasonalFeatureViewSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalFeatureViewSnapshotRequiredCodeRule:
    message: str

    def check(self, item: SeasonalFeatureViewSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalFeatureViewSnapshotRetriesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalFeatureViewSnapshot) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalFeatureViewSnapshotAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalFeatureViewSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class SeasonalFeatureViewSnapshotRequiredCurrencyRule:
    message: str

    def check(self, item: SeasonalFeatureViewSnapshot) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalFeatureViewSnapshotDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalFeatureViewSnapshot) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class SeasonalFeatureViewSnapshotValidator:
    """Runs every rule of a seasonal feature view snapshot."""

    rules: list[SeasonalFeatureViewSnapshotRule]

    def validate(self, item: SeasonalFeatureViewSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalFeatureViewSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalFeatureViewSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_feature_view_snapshot_validator() -> SeasonalFeatureViewSnapshotValidator:
    return SeasonalFeatureViewSnapshotValidator(
        rules=[SeasonalFeatureViewSnapshotRequiredNameRule(message="seasonal feature view snapshot needs this field"), SeasonalFeatureViewSnapshotRequiredCodeRule(message="seasonal feature view snapshot needs an entry"), SeasonalFeatureViewSnapshotRetriesRangeRule(min=64, max=1000), SeasonalFeatureViewSnapshotAllowedNameRule(allowed=["lenient"]), SeasonalFeatureViewSnapshotRequiredCurrencyRule(message="seasonal feature view snapshot needs an entry"), SeasonalFeatureViewSnapshotDiscountRangeRule(min=7.0, max=3900.7)],
    )


@dataclass
class SeasonalFeatureViewSnapshotReport:
    """Totals of seasonal feature view snapshots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_feature_view_snapshot_report(
    title: str,
    items: list[SeasonalFeatureViewSnapshot],
    clock: Clock,
) -> SeasonalFeatureViewSnapshotReport:
    groups: dict[str, list[SeasonalFeatureViewSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalFeatureViewSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return SeasonalFeatureViewSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_seasonal_feature_view_snapshot_code(code: str) -> str:
    """Puts a seasonal feature view snapshot code in its canonical SFVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SFVS-"):
        return clean
    return f"SFVS-{clean.replace(' ', '-')}"


def seasonal_feature_view_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def seasonal_feature_view_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_rollback_thresholds_for_snapshot(items: list[RollbackThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_seasonal_feature_view_snapshots_from_threshold(
    items: list[RollbackThreshold],
) -> list[SeasonalFeatureViewSnapshot]:
    out: list[SeasonalFeatureViewSnapshot] = []
    for item in items:
        derived = new_seasonal_feature_view_snapshot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_seasonal_feature_view_snapshot(item: SeasonalFeatureViewSnapshot) -> str:
    return classify_regional_rollback_variance(item.projected_volume())
