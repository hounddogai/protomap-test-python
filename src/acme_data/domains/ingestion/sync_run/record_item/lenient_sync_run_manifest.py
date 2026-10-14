"""Lenient sync run manifests: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_snapshot.fallback_mapping_window import (
    FallbackMappingWindow,
    classify_fallback_mapping_window,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientSyncRunManifestStatus(StrEnum):
    """Where a lenient sync run manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientSyncRunManifest:
    """The record of a lenient sync run manifest and its current status."""

    code: str
    title: str
    priority: int
    archived: bool
    region: str
    reviewer: str
    grace_days: int
    owner_id: str
    sample_rate: float
    checksum: str
    status: LenientSyncRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSyncRunManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientSyncRunManifestStatus) -> bool:
        match self.status:
            case LenientSyncRunManifestStatus.PLANNED:
                match next_:
                    case LenientSyncRunManifestStatus.SCHEDULED | LenientSyncRunManifestStatus.IN_PROGRESS:
                        return True
                return False
            case LenientSyncRunManifestStatus.SCHEDULED:
                return next_ == LenientSyncRunManifestStatus.IN_PROGRESS or next_ == LenientSyncRunManifestStatus.COMPLETED
            case LenientSyncRunManifestStatus.IN_PROGRESS:
                return next_ == LenientSyncRunManifestStatus.COMPLETED or next_ == LenientSyncRunManifestStatus.CANCELLED
            case LenientSyncRunManifestStatus.COMPLETED:
                match next_:
                    case LenientSyncRunManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientSyncRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient sync run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(self.sample_rate - float(self.priority), 2)

    def copy(self) -> LenientSyncRunManifest:
        return LenientSyncRunManifest(
            code=self.code,
            title=self.title,
            priority=self.priority,
            archived=self.archived,
            region=self.region,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            owner_id=self.owner_id,
            sample_rate=self.sample_rate,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_sync_run_manifest(code: str, title: str) -> LenientSyncRunManifest:
    """Starts a lenient sync run manifest in status planned."""
    return LenientSyncRunManifest(
        code=code,
        title=title,
        priority=0,
        archived=False,
        region="",
        reviewer="",
        grace_days=0,
        owner_id="",
        sample_rate=0.0,
        checksum="",
        status=LenientSyncRunManifestStatus.PLANNED,
    )


class LenientSyncRunManifestRule(Protocol):
    """A rule a lenient sync run manifest must pass. Check returns its problems, or none."""

    def check(self, item: LenientSyncRunManifest) -> list[str]: ...


@dataclass
class LenientSyncRunManifestCodePrefixRule:
    prefix: str

    def check(self, item: LenientSyncRunManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientSyncRunManifestPriorityRangeRule:
    min: int
    max: int

    def check(self, item: LenientSyncRunManifest) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientSyncRunManifestRequiredTitleRule:
    message: str

    def check(self, item: LenientSyncRunManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSyncRunManifestValidator:
    """Runs every rule of a lenient sync run manifest."""

    rules: list[LenientSyncRunManifestRule]

    def validate(self, item: LenientSyncRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientSyncRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSyncRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_sync_run_manifest_validator() -> LenientSyncRunManifestValidator:
    return LenientSyncRunManifestValidator(
        rules=[LenientSyncRunManifestCodePrefixRule(prefix="REF"), LenientSyncRunManifestPriorityRangeRule(min=64, max=86400), LenientSyncRunManifestRequiredTitleRule(message="lenient sync run manifest needs a value")],
    )


@dataclass
class LenientSyncRunManifestView:
    """How screens and exports show a lenient sync run manifest."""

    code: str
    title_text: str
    priority_text: str
    archived: str
    region: str
    reviewer: str
    grace_days: str
    owner_id_text: str
    sample_rate: str
    checksum: str
    status_label: str


def to_lenient_sync_run_manifest_view(item: LenientSyncRunManifest) -> LenientSyncRunManifestView:
    return LenientSyncRunManifestView(
        code=item.code,
        title_text=truncate(item.title, 64),
        priority_text=str(item.priority),
        archived=f"{item.archived}",
        region=item.region,
        reviewer=item.reviewer,
        grace_days=str(item.grace_days),
        owner_id_text=truncate(item.owner_id, 64),
        sample_rate=format(item.sample_rate, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_sync_run_manifest_views(items: list[LenientSyncRunManifest]) -> list[LenientSyncRunManifestView]:
    views: list[LenientSyncRunManifestView] = []
    for item in items:
        views.append(to_lenient_sync_run_manifest_view(item))
    return views


def sum_lenient_sync_run_manifest_view(view: LenientSyncRunManifestView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_grace_days = int(view.grace_days)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_priority) + float(parsed_grace_days) + parsed_sample_rate


@dataclass
class LenientSyncRunManifestReport:
    """Totals of lenient sync run manifests by region."""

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


def build_lenient_sync_run_manifest_report(
    title: str,
    items: list[LenientSyncRunManifest],
    clock: Clock,
) -> LenientSyncRunManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientSyncRunManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_sync_run_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_lenient_sync_run_manifest_code(code: str) -> str:
    """Puts a lenient sync run manifest code in its canonical LSRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSRM-"):
        return clean
    return f"LSRM-{clean.replace(' ', '-')}"


def merge_lenient_sync_run_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_sync_run_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_fallback_mapping_windows_for_manifest(items: list[FallbackMappingWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_lenient_sync_run_manifests_from_window(
    items: list[FallbackMappingWindow],
) -> list[LenientSyncRunManifest]:
    out: list[LenientSyncRunManifest] = []
    for item in items:
        derived = new_lenient_sync_run_manifest(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_lenient_sync_run_manifest(item: LenientSyncRunManifest) -> str:
    return classify_fallback_mapping_window(item.adjusted_load())
