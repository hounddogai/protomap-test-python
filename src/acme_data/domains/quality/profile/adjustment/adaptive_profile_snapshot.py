"""Adaptive profile snapshots: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveProfileSnapshotStatus(StrEnum):
    """Where a adaptive profile snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveProfileSnapshot:
    """A adaptive profile snapshot. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    contact_email: str
    feature_name: str
    schema_version: int
    drift: float
    accuracy: float
    approved: bool
    status: AdaptiveProfileSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveProfileSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveProfileSnapshotStatus) -> bool:
        match self.status:
            case AdaptiveProfileSnapshotStatus.NEW:
                match next_:
                    case AdaptiveProfileSnapshotStatus.QUEUED:
                        return True
                return False
            case AdaptiveProfileSnapshotStatus.QUEUED:
                return next_ == AdaptiveProfileSnapshotStatus.RUNNING or next_ == AdaptiveProfileSnapshotStatus.DONE
            case AdaptiveProfileSnapshotStatus.RUNNING:
                return next_ == AdaptiveProfileSnapshotStatus.DONE or next_ == AdaptiveProfileSnapshotStatus.FAILED
            case AdaptiveProfileSnapshotStatus.DONE:
                return next_ == AdaptiveProfileSnapshotStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveProfileSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive profile snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.window_days) - self.drift, 2)

    def copy(self) -> AdaptiveProfileSnapshot:
        return AdaptiveProfileSnapshot(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            contact_email=self.contact_email,
            feature_name=self.feature_name,
            schema_version=self.schema_version,
            drift=self.drift,
            accuracy=self.accuracy,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_profile_snapshot(code: str, name: str) -> AdaptiveProfileSnapshot:
    """Starts a adaptive profile snapshot in status new."""
    return AdaptiveProfileSnapshot(
        code=code,
        name=name,
        window_days=0,
        contact_email="",
        feature_name="",
        schema_version=0,
        drift=0.0,
        accuracy=0.0,
        approved=False,
        status=AdaptiveProfileSnapshotStatus.NEW,
    )


class AdaptiveProfileSnapshotRule(Protocol):
    """A rule a adaptive profile snapshot must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveProfileSnapshot) -> list[str]: ...


@dataclass
class AdaptiveProfileSnapshotRequiredContactEmailRule:
    message: str

    def check(self, item: AdaptiveProfileSnapshot) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileSnapshotRequiredNameRule:
    message: str

    def check(self, item: AdaptiveProfileSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileSnapshotDriftRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveProfileSnapshot) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveProfileSnapshotRequiredFeatureNameRule:
    message: str

    def check(self, item: AdaptiveProfileSnapshot) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileSnapshotValidator:
    """Runs every rule of a adaptive profile snapshot."""

    rules: list[AdaptiveProfileSnapshotRule]

    def validate(self, item: AdaptiveProfileSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveProfileSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveProfileSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_profile_snapshot_validator() -> AdaptiveProfileSnapshotValidator:
    return AdaptiveProfileSnapshotValidator(
        rules=[AdaptiveProfileSnapshotRequiredContactEmailRule(message="adaptive profile snapshot needs this field"), AdaptiveProfileSnapshotRequiredNameRule(message="adaptive profile snapshot needs this field"), AdaptiveProfileSnapshotDriftRangeRule(min=7.3, max=3911.4), AdaptiveProfileSnapshotRequiredFeatureNameRule(message="adaptive profile snapshot needs this field")],
    )


@dataclass
class AdaptiveProfileSnapshotView:
    """How screens and exports show a adaptive profile snapshot."""

    code_text: str
    name: str
    window_days_text: str
    contact_email_text: str
    feature_name_text: str
    schema_version_text: str
    drift_text: str
    accuracy_text: str
    approved_text: str
    status_label: str


def to_adaptive_profile_snapshot_view(item: AdaptiveProfileSnapshot) -> AdaptiveProfileSnapshotView:
    return AdaptiveProfileSnapshotView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 80),
        window_days_text=str(item.window_days),
        contact_email_text=item.contact_email,
        feature_name_text=truncate(item.feature_name, 40),
        schema_version_text=str(item.schema_version),
        drift_text=format(item.drift, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_profile_snapshot_views(items: list[AdaptiveProfileSnapshot]) -> list[AdaptiveProfileSnapshotView]:
    views: list[AdaptiveProfileSnapshotView] = []
    for item in items:
        views.append(to_adaptive_profile_snapshot_view(item))
    return views


def sum_adaptive_profile_snapshot_view(view: AdaptiveProfileSnapshotView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_schema_version = int(view.schema_version_text)
    parsed_drift = float(view.drift_text)
    return float(parsed_window_days) + float(parsed_schema_version) + parsed_drift


@dataclass
class AdaptiveProfileSnapshotReport:
    """Totals of adaptive profile snapshots by name."""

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


def build_adaptive_profile_snapshot_report(
    title: str,
    items: list[AdaptiveProfileSnapshot],
    clock: Clock,
) -> AdaptiveProfileSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveProfileSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_profile_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_adaptive_profile_snapshot(score: float) -> str:
    """Names the band a adaptive profile snapshot score falls in."""
    if score < 50.5:
        return "ok"
    if score < 50.6:
        return "watch"
    if score < 77.0:
        return "minimal"
    return "elevated"


def adaptive_profile_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def adaptive_profile_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
