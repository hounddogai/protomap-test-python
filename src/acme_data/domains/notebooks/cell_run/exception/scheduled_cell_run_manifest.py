"""Scheduled cell run manifests: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.cycle.export_cycle import ExportCycle
from acme_data.domains.notebooks.export_item.cycle.export_entry import classify_export_entry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCellRunManifestStatus(StrEnum):
    """Where a scheduled cell run manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledCellRunManifest:
    """One scheduled cell run manifest, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    threshold: float
    partition: str
    version: int
    accuracy: float
    ratio: float
    active: bool
    grace_days: int
    status: ScheduledCellRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCellRunManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCellRunManifestStatus) -> bool:
        match self.status:
            case ScheduledCellRunManifestStatus.REQUESTED:
                match next_:
                    case ScheduledCellRunManifestStatus.REVOKED:
                        return True
                return False
            case ScheduledCellRunManifestStatus.GRANTED:
                return next_ == ScheduledCellRunManifestStatus.EXPIRED
            case ScheduledCellRunManifestStatus.REVOKED:
                return next_ == ScheduledCellRunManifestStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledCellRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cell run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_load(self) -> float:
        return round(float(self.version) + float(self.grace_days), 2)

    def copy(self) -> ScheduledCellRunManifest:
        return ScheduledCellRunManifest(
            code=self.code,
            title=self.title,
            notes=self.notes,
            threshold=self.threshold,
            partition=self.partition,
            version=self.version,
            accuracy=self.accuracy,
            ratio=self.ratio,
            active=self.active,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_cell_run_manifest(code: str, title: str) -> ScheduledCellRunManifest:
    """Starts a scheduled cell run manifest in status requested."""
    return ScheduledCellRunManifest(
        code=code,
        title=title,
        notes="",
        threshold=0.0,
        partition="",
        version=0,
        accuracy=0.0,
        ratio=0.0,
        active=False,
        grace_days=0,
        status=ScheduledCellRunManifestStatus.REQUESTED,
    )


class ScheduledCellRunManifestModifier(Protocol):
    """One step of the scheduled cell run manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCellRunManifest, value: float) -> float: ...


@dataclass
class TieredScheduledCellRunManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledCellRunManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledCellRunManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledCellRunManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledCellRunManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCellRunManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleScheduledCellRunManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledCellRunManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledCellRunManifestEngine:
    """Runs the scheduled cell run manifest steps in order and keeps a trace of each."""

    steps: list[ScheduledCellRunManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledCellRunManifest) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledCellRunManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_cell_run_manifest_engine(flags: Registry) -> ScheduledCellRunManifestEngine:
    return ScheduledCellRunManifestEngine(
        steps=[TieredScheduledCellRunManifestAdjuster(bounds=[1918.0, 6560.0, 7845.0, 8408.0], rates=[1.0, 0.87, 1.07, 1.16]), CapScheduledCellRunManifestAdjuster(cap=23840.0), FlaggedScheduledCellRunManifestAdjuster(flags=flags, flag="scheduled-cell-run-manifest-rolling", percent=-7.3), TitleScheduledCellRunManifestAdjuster(factors={"north": 1.06})],
        trace=[],
        floor=3.1,
        ceiling=8313.9,
    )


@dataclass
class ScheduledCellRunManifestView:
    """How screens and exports show a scheduled cell run manifest."""

    code_text: str
    title_text: str
    notes: str
    threshold: str
    partition: str
    version_text: str
    accuracy: str
    ratio: str
    active: str
    grace_days: str
    status_label: str


def to_scheduled_cell_run_manifest_view(item: ScheduledCellRunManifest) -> ScheduledCellRunManifestView:
    return ScheduledCellRunManifestView(
        code_text=item.code,
        title_text=item.title,
        notes=item.notes,
        threshold=format(item.threshold, ".2f"),
        partition=item.partition,
        version_text=str(item.version),
        accuracy=format(item.accuracy, ".2f"),
        ratio=format(item.ratio, ".2f"),
        active=f"{item.active}",
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cell_run_manifest_views(
    items: list[ScheduledCellRunManifest],
) -> list[ScheduledCellRunManifestView]:
    views: list[ScheduledCellRunManifestView] = []
    for item in items:
        views.append(to_scheduled_cell_run_manifest_view(item))
    return views


def sum_scheduled_cell_run_manifest_view(view: ScheduledCellRunManifestView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_version = int(view.version_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_threshold + float(parsed_version) + parsed_accuracy


@dataclass
class ScheduledCellRunManifestReport:
    """Totals of scheduled cell run manifests by title."""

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


def build_scheduled_cell_run_manifest_report(
    title: str,
    items: list[ScheduledCellRunManifest],
    clock: Clock,
) -> ScheduledCellRunManifestReport:
    groups: dict[str, list[ScheduledCellRunManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCellRunManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return ScheduledCellRunManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_cell_run_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_cell_run_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_scheduled_cell_run_manifest_code(code: str) -> str:
    """Puts a scheduled cell run manifest code in its canonical SCRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRM-"):
        return clean
    return f"SCRM-{clean.replace(' ', '-')}"


def probe_scheduled_cell_run_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cell-run-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_export_cycles_for_manifest(items: list[ExportCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_scheduled_cell_run_manifests_from_cycle(items: list[ExportCycle]) -> list[ScheduledCellRunManifest]:
    out: list[ScheduledCellRunManifest] = []
    for item in items:
        derived = new_scheduled_cell_run_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_scheduled_cell_run_manifest(item: ScheduledCellRunManifest) -> str:
    return classify_export_entry(item.net_load())
