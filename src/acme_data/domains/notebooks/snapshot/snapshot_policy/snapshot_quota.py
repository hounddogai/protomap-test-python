"""Snapshot quotas: the record, its calculation, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.batch.manual_notebook_audit import manual_notebook_audit_bucket
from acme_data.domains.notebooks.notebook.batch.rolling_notebook_window import RollingNotebookWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SnapshotQuotaStatus(StrEnum):
    """Where a snapshot quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SnapshotQuota:
    """The record of a snapshot quota and its current status."""

    code: str
    title: str
    cost: float
    external_ref: str
    attempts: int
    label: str
    dataset_id: str
    reviewer: str
    approved: bool
    pinned: bool
    status: SnapshotQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotQuotaStatus) -> bool:
        match self.status:
            case SnapshotQuotaStatus.CREATED:
                return next_ == SnapshotQuotaStatus.PUBLISHED or next_ == SnapshotQuotaStatus.RETIRED
            case SnapshotQuotaStatus.VALIDATED:
                return next_ == SnapshotQuotaStatus.PUBLISHED or next_ == SnapshotQuotaStatus.RETIRED
            case SnapshotQuotaStatus.PUBLISHED:
                return next_ == SnapshotQuotaStatus.RETIRED
        return False

    def move_to(self, next_: SnapshotQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(self.cost - float(self.attempts), 2)

    def copy(self) -> SnapshotQuota:
        return SnapshotQuota(
            code=self.code,
            title=self.title,
            cost=self.cost,
            external_ref=self.external_ref,
            attempts=self.attempts,
            label=self.label,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            approved=self.approved,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_snapshot_quota(code: str, title: str) -> SnapshotQuota:
    """Starts a snapshot quota in status created."""
    return SnapshotQuota(
        code=code,
        title=title,
        cost=0.0,
        external_ref="",
        attempts=0,
        label="",
        dataset_id="",
        reviewer="",
        approved=False,
        pinned=False,
        status=SnapshotQuotaStatus.CREATED,
    )


class SnapshotQuotaStep(Protocol):
    """One step of the snapshot quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotQuota, value: float) -> float: ...


@dataclass
class TitleSnapshotQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SnapshotQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSnapshotQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotQuotaAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: SnapshotQuota, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MinimumSnapshotQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SnapshotQuotaEngine:
    """Runs the snapshot quota steps in order and keeps a trace of each."""

    steps: list[SnapshotQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotQuota) -> float:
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

    def evaluate_all(self, items: list[SnapshotQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_quota_engine() -> SnapshotQuotaEngine:
    return SnapshotQuotaEngine(
        steps=[TitleSnapshotQuotaAdjuster(factors={"central": 1.25}), RoundingSnapshotQuotaAdjuster(step=0.1), SnapshotQuotaAttemptsOffsetAdjuster(weight=0.28), MinimumSnapshotQuotaAdjuster(minimum=9.8)],
        trace=[],
        floor=1.7,
        ceiling=38831.4,
    )


@dataclass
class SnapshotQuotaView:
    """How screens and exports show a snapshot quota."""

    code_text: str
    title: str
    cost_text: str
    external_ref: str
    attempts: str
    label_text: str
    dataset_id_text: str
    reviewer_text: str
    approved_text: str
    pinned: str
    status_label: str


def to_snapshot_quota_view(item: SnapshotQuota) -> SnapshotQuotaView:
    return SnapshotQuotaView(
        code_text=truncate(item.code, 80),
        title=item.title,
        cost_text=format(item.cost, ".2f"),
        external_ref=item.external_ref,
        attempts=str(item.attempts),
        label_text=truncate(item.label, 40),
        dataset_id_text=item.dataset_id,
        reviewer_text=item.reviewer,
        approved_text=f"{item.approved}",
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_quota_views(items: list[SnapshotQuota]) -> list[SnapshotQuotaView]:
    views: list[SnapshotQuotaView] = []
    for item in items:
        views.append(to_snapshot_quota_view(item))
    return views


def sum_snapshot_quota_view(view: SnapshotQuotaView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_attempts = int(view.attempts)
    return parsed_cost + float(parsed_attempts)


@dataclass
class SnapshotQuotaReport:
    """Totals of snapshot quotas by title."""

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


def build_snapshot_quota_report(title: str, items: list[SnapshotQuota], clock: Clock) -> SnapshotQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_snapshot_quota_code(code: str) -> str:
    """Puts a snapshot quota code in its canonical SQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQ-"):
        return clean
    return f"SQ-{clean.replace(' ', '-')}"


def snapshot_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_snapshot_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_notebook_windows_for_quota(items: list[RollingNotebookWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_snapshot_quotas_from_window(items: list[RollingNotebookWindow]) -> list[SnapshotQuota]:
    out: list[SnapshotQuota] = []
    for item in items:
        derived = new_snapshot_quota(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_snapshot_quota(item: SnapshotQuota) -> str:
    return manual_notebook_audit_bucket(item.net_value())
