"""Rolling snapshot notices: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.forecast.export_forecast import normalize_export_forecast_code
from acme_data.domains.notebooks.export_item.forecast.strict_export_threshold import StrictExportThreshold
from acme_data.domains.notebooks.notebook.notebook_baseline.strict_notebook_baseline import (
    classify_strict_notebook_baseline,
)
from acme_data.domains.notebooks.notebook.notebook_baseline.strict_notebook_claim import StrictNotebookClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingSnapshotNoticeStatus(StrEnum):
    """Where a rolling snapshot notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingSnapshotNotice:
    """A rolling snapshot notice as the snapshot team keeps it."""

    code: str
    label: str
    currency: str
    floor_value: float
    pinned: bool
    expires_at: int
    version: int
    status: RollingSnapshotNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSnapshotNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingSnapshotNoticeStatus) -> bool:
        match self.status:
            case RollingSnapshotNoticeStatus.NEW:
                return next_ == RollingSnapshotNoticeStatus.RUNNING or next_ == RollingSnapshotNoticeStatus.DONE
            case RollingSnapshotNoticeStatus.QUEUED:
                return next_ == RollingSnapshotNoticeStatus.DONE
            case RollingSnapshotNoticeStatus.RUNNING:
                match next_:
                    case RollingSnapshotNoticeStatus.DONE | RollingSnapshotNoticeStatus.FAILED:
                        return True
                return False
            case RollingSnapshotNoticeStatus.DONE:
                match next_:
                    case RollingSnapshotNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingSnapshotNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling snapshot notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.floor_value * float(self.version), 2)

    def copy(self) -> RollingSnapshotNotice:
        return RollingSnapshotNotice(
            code=self.code,
            label=self.label,
            currency=self.currency,
            floor_value=self.floor_value,
            pinned=self.pinned,
            expires_at=self.expires_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_snapshot_notice(code: str, label: str) -> RollingSnapshotNotice:
    """Starts a rolling snapshot notice in status new."""
    return RollingSnapshotNotice(
        code=code,
        label=label,
        currency="",
        floor_value=0.0,
        pinned=False,
        expires_at=0,
        version=0,
        status=RollingSnapshotNoticeStatus.NEW,
    )


class RollingSnapshotNoticeRule(Protocol):
    """A rule a rolling snapshot notice must pass. Check returns its problems, or none."""

    def check(self, item: RollingSnapshotNotice) -> list[str]: ...


@dataclass
class RollingSnapshotNoticeCurrencyLengthRule:
    max_length: int

    def check(self, item: RollingSnapshotNotice) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSnapshotNoticeVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingSnapshotNotice) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSnapshotNoticeRequiredCurrencyRule:
    message: str

    def check(self, item: RollingSnapshotNotice) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSnapshotNoticeRequiredLabelRule:
    message: str

    def check(self, item: RollingSnapshotNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSnapshotNoticeValidator:
    """Runs every rule of a rolling snapshot notice."""

    rules: list[RollingSnapshotNoticeRule]

    def validate(self, item: RollingSnapshotNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSnapshotNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSnapshotNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_snapshot_notice_validator() -> RollingSnapshotNoticeValidator:
    return RollingSnapshotNoticeValidator(
        rules=[RollingSnapshotNoticeCurrencyLengthRule(max_length=3600), RollingSnapshotNoticeVersionRangeRule(min=32, max=64), RollingSnapshotNoticeRequiredCurrencyRule(message="rolling snapshot notice needs a value"), RollingSnapshotNoticeRequiredLabelRule(message="rolling snapshot notice needs an entry")],
    )


@dataclass
class RollingSnapshotNoticeView:
    """How screens and exports show a rolling snapshot notice."""

    code: str
    label: str
    currency: str
    floor_value: str
    pinned: str
    expires_at: str
    version_text: str
    status_label: str


def to_rolling_snapshot_notice_view(item: RollingSnapshotNotice) -> RollingSnapshotNoticeView:
    return RollingSnapshotNoticeView(
        code=item.code,
        label=item.label,
        currency=item.currency,
        floor_value=format(item.floor_value, ".2f"),
        pinned=f"{item.pinned}",
        expires_at=str(item.expires_at),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_snapshot_notice_views(items: list[RollingSnapshotNotice]) -> list[RollingSnapshotNoticeView]:
    views: list[RollingSnapshotNoticeView] = []
    for item in items:
        views.append(to_rolling_snapshot_notice_view(item))
    return views


def sum_rolling_snapshot_notice_view(view: RollingSnapshotNoticeView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_expires_at = int(view.expires_at)
    parsed_version = int(view.version_text)
    return parsed_floor_value + float(parsed_expires_at) + float(parsed_version)


@dataclass
class RollingSnapshotNoticeReport:
    """Totals of rolling snapshot notices by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rolling_snapshot_notice_report(
    title: str,
    items: list[RollingSnapshotNotice],
    clock: Clock,
) -> RollingSnapshotNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingSnapshotNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rolling_snapshot_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-snapshot-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_snapshot_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_rolling_snapshot_notice(score: float) -> str:
    """Names the band a rolling snapshot notice score falls in."""
    if score < 37.7:
        return "critical"
    if score < 66.8:
        return "ok"
    if score < 82.7:
        return "high"
    if score < 88.2:
        return "low"
    return "minimal"


def summarize_strict_notebook_claims_for_notice(items: list[StrictNotebookClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_rolling_snapshot_notices_from_claim(items: list[StrictNotebookClaim]) -> list[RollingSnapshotNotice]:
    out: list[RollingSnapshotNotice] = []
    for item in items:
        derived = new_rolling_snapshot_notice(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_rolling_snapshot_notice(item: RollingSnapshotNotice) -> str:
    return classify_strict_notebook_baseline(item.effective_value())


def summarize_strict_export_thresholds_for_notice(items: list[StrictExportThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_rolling_snapshot_notices_from_threshold(
    items: list[StrictExportThreshold],
) -> list[RollingSnapshotNotice]:
    out: list[RollingSnapshotNotice] = []
    for item in items:
        derived = new_rolling_snapshot_notice(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_rolling_snapshot_notice(item: RollingSnapshotNotice) -> str:
    return normalize_export_forecast_code(item.code)
