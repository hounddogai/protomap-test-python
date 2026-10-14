"""Regional metric snapshots: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalMetricSnapshotStatus(StrEnum):
    """Where a regional metric snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalMetricSnapshot:
    """A regional metric snapshot as the metric team keeps it."""

    code: str
    title: str
    expires_at: int
    revision: int
    floor_value: float
    owner_id: str
    label: str
    model_id: str
    checksum: str
    status: RegionalMetricSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricSnapshotStatus) -> bool:
        match self.status:
            case RegionalMetricSnapshotStatus.CREATED:
                match next_:
                    case RegionalMetricSnapshotStatus.VALIDATED:
                        return True
                return False
            case RegionalMetricSnapshotStatus.VALIDATED:
                return next_ == RegionalMetricSnapshotStatus.PUBLISHED or next_ == RegionalMetricSnapshotStatus.RETIRED
            case RegionalMetricSnapshotStatus.PUBLISHED:
                match next_:
                    case RegionalMetricSnapshotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalMetricSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.expires_at) * float(self.revision), 2)

    def copy(self) -> RegionalMetricSnapshot:
        return RegionalMetricSnapshot(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            revision=self.revision,
            floor_value=self.floor_value,
            owner_id=self.owner_id,
            label=self.label,
            model_id=self.model_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_metric_snapshot(code: str, title: str) -> RegionalMetricSnapshot:
    """Starts a regional metric snapshot in status created."""
    return RegionalMetricSnapshot(
        code=code,
        title=title,
        expires_at=0,
        revision=0,
        floor_value=0.0,
        owner_id="",
        label="",
        model_id="",
        checksum="",
        status=RegionalMetricSnapshotStatus.CREATED,
    )


class RegionalMetricSnapshotRule(Protocol):
    """A rule a regional metric snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricSnapshot) -> list[str]: ...


@dataclass
class RegionalMetricSnapshotRequiredLabelRule:
    message: str

    def check(self, item: RegionalMetricSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: RegionalMetricSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricSnapshotRequiredCodeRule:
    message: str

    def check(self, item: RegionalMetricSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricSnapshotFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMetricSnapshot) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class RegionalMetricSnapshotValidator:
    """Runs every rule of a regional metric snapshot."""

    rules: list[RegionalMetricSnapshotRule]

    def validate(self, item: RegionalMetricSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMetricSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_snapshot_validator() -> RegionalMetricSnapshotValidator:
    return RegionalMetricSnapshotValidator(
        rules=[RegionalMetricSnapshotRequiredLabelRule(message="regional metric snapshot needs a value"), RegionalMetricSnapshotLabelLengthRule(max_length=32), RegionalMetricSnapshotRequiredCodeRule(message="regional metric snapshot needs this field"), RegionalMetricSnapshotFloorValueRangeRule(min=7.0, max=335.6)],
    )


class RegionalMetricSnapshotAdjuster(Protocol):
    """One step of the regional metric snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMetricSnapshot, value: float) -> float: ...


@dataclass
class RoundingRegionalMetricSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMetricSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleRegionalMetricSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalMetricSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRegionalMetricSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMetricSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRegionalMetricSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalMetricSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalMetricSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalMetricSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalMetricSnapshotEngine:
    """Runs the regional metric snapshot steps in order and keeps a trace of each."""

    steps: list[RegionalMetricSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalMetricSnapshot) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalMetricSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_metric_snapshot_engine(flags: Registry) -> RegionalMetricSnapshotEngine:
    return RegionalMetricSnapshotEngine(
        steps=[RoundingRegionalMetricSnapshotAdjuster(step=0.1), TitleRegionalMetricSnapshotAdjuster(factors={"retail": 0.83, "south": 1.09}), TieredRegionalMetricSnapshotAdjuster(bounds=[700.0, 828.0, 8232.0, 8968.0], rates=[1.03, 0.94, 0.88, 0.99]), CapRegionalMetricSnapshotAdjuster(cap=43770.0), FlaggedRegionalMetricSnapshotAdjuster(flags=flags, flag="regional-metric-snapshot-pending", percent=-6.7)],
        trace=[],
        floor=0.1,
        ceiling=51136.2,
    )


@dataclass
class RegionalMetricSnapshotView:
    """How screens and exports show a regional metric snapshot."""

    code_text: str
    title: str
    expires_at_text: str
    revision_text: str
    floor_value: str
    owner_id_text: str
    label_text: str
    model_id: str
    checksum: str
    status_label: str


def to_regional_metric_snapshot_view(item: RegionalMetricSnapshot) -> RegionalMetricSnapshotView:
    return RegionalMetricSnapshotView(
        code_text=truncate(item.code, 120),
        title=item.title,
        expires_at_text=str(item.expires_at),
        revision_text=str(item.revision),
        floor_value=format(item.floor_value, ".2f"),
        owner_id_text=truncate(item.owner_id, 40),
        label_text=item.label,
        model_id=item.model_id,
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_regional_metric_snapshot_views(items: list[RegionalMetricSnapshot]) -> list[RegionalMetricSnapshotView]:
    views: list[RegionalMetricSnapshotView] = []
    for item in items:
        views.append(to_regional_metric_snapshot_view(item))
    return views


def sum_regional_metric_snapshot_view(view: RegionalMetricSnapshotView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_revision = int(view.revision_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_expires_at) + float(parsed_revision) + parsed_floor_value


@dataclass
class RegionalMetricSnapshotReport:
    """Totals of regional metric snapshots by title."""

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


def build_regional_metric_snapshot_report(
    title: str,
    items: list[RegionalMetricSnapshot],
    clock: Clock,
) -> RegionalMetricSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalMetricSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_regional_metric_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-metric-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_metric_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_metric_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def regional_metric_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31872.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31872.0:
            break
        spent += amount
        accepted += 1
    return accepted
