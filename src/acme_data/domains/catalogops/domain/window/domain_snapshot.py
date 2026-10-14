"""Domain snapshots: the record, its calculation, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.bundle.certification_bundle import CertificationBundle
from acme_data.domains.catalogops.certification.bundle.certification_forecast import classify_certification_forecast
from acme_data.domains.catalogops.steward.allocation.steward_allocation import classify_steward_allocation
from acme_data.domains.catalogops.steward.allocation.steward_milestone import StewardMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainSnapshotStatus(StrEnum):
    """Where a domain snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DomainSnapshot:
    """A domain snapshot. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    active: bool
    feature_name: str
    window_days: int
    ceiling: float
    retries: int
    status: DomainSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DomainSnapshotStatus) -> bool:
        match self.status:
            case DomainSnapshotStatus.IDLE:
                match next_:
                    case DomainSnapshotStatus.DRAINING:
                        return True
                return False
            case DomainSnapshotStatus.WARMING:
                return next_ == DomainSnapshotStatus.READY or next_ == DomainSnapshotStatus.DRAINING
            case DomainSnapshotStatus.READY:
                match next_:
                    case DomainSnapshotStatus.DRAINING:
                        return True
                return False
            case DomainSnapshotStatus.DRAINING:
                match next_:
                    case DomainSnapshotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'domain snapshot'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.ceiling * float(self.retries), 2)

    def copy(self) -> DomainSnapshot:
        return DomainSnapshot(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            active=self.active,
            feature_name=self.feature_name,
            window_days=self.window_days,
            ceiling=self.ceiling,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_domain_snapshot(code: str, name: str) -> DomainSnapshot:
    """Starts a domain snapshot in status idle."""
    return DomainSnapshot(
        code=code,
        name=name,
        dataset_id="",
        active=False,
        feature_name="",
        window_days=0,
        ceiling=0.0,
        retries=0,
        status=DomainSnapshotStatus.IDLE,
    )


class DomainSnapshotModifier(Protocol):
    """One step of the domain snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainSnapshot, value: float) -> float: ...


@dataclass
class FlaggedDomainSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDomainSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameDomainSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DomainSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDomainSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainSnapshotEngine:
    """Runs the domain snapshot steps in order and keeps a trace of each."""

    steps: list[DomainSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainSnapshot) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[DomainSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_snapshot_engine(flags: Registry) -> DomainSnapshotEngine:
    return DomainSnapshotEngine(
        steps=[FlaggedDomainSnapshotAdjuster(flags=flags, flag="domain-snapshot-strict", percent=1.4), CapDomainSnapshotAdjuster(cap=26417.0), NameDomainSnapshotAdjuster(factors={"central": 1.08, "online": 1.08}), PercentDomainSnapshotAdjuster(percent=8.8)],
        trace=[],
        floor=1.8,
        ceiling=1790.2,
    )


@dataclass
class DomainSnapshotView:
    """How screens and exports show a domain snapshot."""

    code_text: str
    name: str
    dataset_id: str
    active_text: str
    feature_name_text: str
    window_days: str
    ceiling: str
    retries: str
    status_label: str


def to_domain_snapshot_view(item: DomainSnapshot) -> DomainSnapshotView:
    return DomainSnapshotView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 80),
        dataset_id=item.dataset_id,
        active_text=f"{item.active}",
        feature_name_text=truncate(item.feature_name, 80),
        window_days=str(item.window_days),
        ceiling=format(item.ceiling, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_domain_snapshot_views(items: list[DomainSnapshot]) -> list[DomainSnapshotView]:
    views: list[DomainSnapshotView] = []
    for item in items:
        views.append(to_domain_snapshot_view(item))
    return views


def sum_domain_snapshot_view(view: DomainSnapshotView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ceiling = float(view.ceiling)
    parsed_retries = int(view.retries)
    return float(parsed_window_days) + parsed_ceiling + float(parsed_retries)


@dataclass
class DomainSnapshotReport:
    """Totals of domain snapshots by name."""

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


def build_domain_snapshot_report(title: str, items: list[DomainSnapshot], clock: Clock) -> DomainSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return DomainSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_domain_snapshot(score: float) -> str:
    """Names the band a domain snapshot score falls in."""
    if score < 62.9:
        return "low"
    if score < 82.3:
        return "critical"
    if score < 95.9:
        return "ok"
    return "minimal"


def domain_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_domain_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_domain_snapshot_code(code: str) -> str:
    """Puts a domain snapshot code in its canonical DS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DS-"):
        return clean
    return f"DS-{clean.replace(' ', '-')}"


def summarize_steward_milestones_for_snapshot(items: list[StewardMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_domain_snapshots_from_milestone(items: list[StewardMilestone]) -> list[DomainSnapshot]:
    out: list[DomainSnapshot] = []
    for item in items:
        derived = new_domain_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_domain_snapshot(item: DomainSnapshot) -> str:
    return classify_steward_allocation(item.weighted_volume())


def summarize_certification_bundles_for_snapshot(items: list[CertificationBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_domain_snapshots_from_bundle(items: list[CertificationBundle]) -> list[DomainSnapshot]:
    out: list[DomainSnapshot] = []
    for item in items:
        derived = new_domain_snapshot(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_domain_snapshot(item: DomainSnapshot) -> str:
    return classify_certification_forecast(item.weighted_volume())
