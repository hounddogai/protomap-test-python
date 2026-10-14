"""Sync run quotas: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.score.connector_score import ConnectorScore, connector_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SyncRunQuotaStatus(StrEnum):
    """Where a sync run quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SyncRunQuota:
    """A sync run quota as the sync run team keeps it."""

    code: str
    label: str
    segment: str
    locale: str
    model_id: str
    priority: int
    category: str
    active: bool
    status: SyncRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SyncRunQuotaStatus) -> bool:
        match self.status:
            case SyncRunQuotaStatus.OPEN:
                match next_:
                    case SyncRunQuotaStatus.IN_REVIEW | SyncRunQuotaStatus.REOPENED:
                        return True
                return False
            case SyncRunQuotaStatus.IN_REVIEW:
                return next_ == SyncRunQuotaStatus.RESOLVED or next_ == SyncRunQuotaStatus.ARCHIVED
            case SyncRunQuotaStatus.RESOLVED:
                return next_ == SyncRunQuotaStatus.ARCHIVED
            case SyncRunQuotaStatus.REOPENED:
                return next_ == SyncRunQuotaStatus.ARCHIVED
        return False

    def move_to(self, next_: SyncRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> SyncRunQuota:
        return SyncRunQuota(
            code=self.code,
            label=self.label,
            segment=self.segment,
            locale=self.locale,
            model_id=self.model_id,
            priority=self.priority,
            category=self.category,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_sync_run_quota(code: str, label: str) -> SyncRunQuota:
    """Starts a sync run quota in status open."""
    return SyncRunQuota(
        code=code,
        label=label,
        segment="",
        locale="",
        model_id="",
        priority=0,
        category="",
        active=False,
        status=SyncRunQuotaStatus.OPEN,
    )


class SyncRunQuotaRule(Protocol):
    """A rule a sync run quota must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunQuota) -> list[str]: ...


@dataclass
class SyncRunQuotaCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunQuotaPriorityRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunQuota) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunQuotaLabelLengthRule:
    max_length: int

    def check(self, item: SyncRunQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SyncRunQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class SyncRunQuotaRequiredLabelRule:
    message: str

    def check(self, item: SyncRunQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunQuotaRequiredLocaleRule:
    message: str

    def check(self, item: SyncRunQuota) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunQuotaValidator:
    """Runs every rule of a sync run quota."""

    rules: list[SyncRunQuotaRule]

    def validate(self, item: SyncRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_quota_validator() -> SyncRunQuotaValidator:
    return SyncRunQuotaValidator(
        rules=[SyncRunQuotaCodeLengthRule(max_length=86400), SyncRunQuotaPriorityRangeRule(min=120, max=1000), SyncRunQuotaLabelLengthRule(max_length=16), SyncRunQuotaAllowedCodeRule(allowed=["adaptive"]), SyncRunQuotaRequiredLabelRule(message="sync run quota needs this field"), SyncRunQuotaRequiredLocaleRule(message="sync run quota needs a value")],
    )


class SyncRunQuotaStep(Protocol):
    """One step of the sync run quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunQuota, value: float) -> float: ...


@dataclass
class SyncRunQuotaPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: SyncRunQuota, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentSyncRunQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSyncRunQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSyncRunQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSyncRunQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSyncRunQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunQuotaEngine:
    """Runs the sync run quota steps in order and keeps a trace of each."""

    steps: list[SyncRunQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunQuota) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_quota_engine(flags: Registry) -> SyncRunQuotaEngine:
    return SyncRunQuotaEngine(
        steps=[SyncRunQuotaPriorityOffsetAdjuster(weight=0.44), PercentSyncRunQuotaAdjuster(percent=-12.6), CapSyncRunQuotaAdjuster(cap=7952.0), MinimumSyncRunQuotaAdjuster(minimum=7.5), TieredSyncRunQuotaAdjuster(bounds=[226.0, 1426.0, 4226.0, 5883.0], rates=[1.01, 1.09, 0.96, 0.88]), FlaggedSyncRunQuotaAdjuster(flags=flags, flag="sync-run-quota-fallback", percent=-6.5)],
        trace=[],
        floor=0.0,
        ceiling=83496.5,
    )


@dataclass
class SyncRunQuotaView:
    """How screens and exports show a sync run quota."""

    code: str
    label: str
    segment: str
    locale: str
    model_id: str
    priority: str
    category: str
    active: str
    status_label: str


def to_sync_run_quota_view(item: SyncRunQuota) -> SyncRunQuotaView:
    return SyncRunQuotaView(
        code=item.code,
        label=item.label,
        segment=item.segment,
        locale=truncate(item.locale, 120),
        model_id=item.model_id,
        priority=str(item.priority),
        category=truncate(item.category, 64),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_quota_views(items: list[SyncRunQuota]) -> list[SyncRunQuotaView]:
    views: list[SyncRunQuotaView] = []
    for item in items:
        views.append(to_sync_run_quota_view(item))
    return views


def sum_sync_run_quota_view(view: SyncRunQuotaView) -> float:
    parsed_priority = int(view.priority)
    return float(parsed_priority)


@dataclass
class SyncRunQuotaReport:
    """Totals of sync run quotas by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_sync_run_quota_report(title: str, items: list[SyncRunQuota], clock: Clock) -> SyncRunQuotaReport:
    groups: dict[str, list[SyncRunQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SyncRunQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def sync_run_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_sync_run_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71851.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71851.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_connector_scores_for_quota(items: list[ConnectorScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_sync_run_quotas_from_score(items: list[ConnectorScore]) -> list[SyncRunQuota]:
    out: list[SyncRunQuota] = []
    for item in items:
        derived = new_sync_run_quota(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_sync_run_quota(item: SyncRunQuota) -> float:
    return connector_score_weight(7, True)
