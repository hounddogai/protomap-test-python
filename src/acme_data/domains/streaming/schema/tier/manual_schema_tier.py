"""Manual schema tiers: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualSchemaTierStatus(StrEnum):
    """Where a manual schema tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualSchemaTier:
    """A manual schema tier as the schema team keeps it."""

    code: str
    title: str
    updated_at: int
    locale: str
    reviewer: str
    ends_at: int
    schema_version: int
    ratio: float
    phone: str
    bytes_scanned: int
    status: ManualSchemaTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSchemaTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualSchemaTierStatus) -> bool:
        match self.status:
            case ManualSchemaTierStatus.PROPOSED:
                return next_ == ManualSchemaTierStatus.REJECTED or next_ == ManualSchemaTierStatus.WITHDRAWN
            case ManualSchemaTierStatus.APPROVED:
                return next_ == ManualSchemaTierStatus.REJECTED or next_ == ManualSchemaTierStatus.WITHDRAWN
            case ManualSchemaTierStatus.REJECTED:
                return next_ == ManualSchemaTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualSchemaTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schema tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(float(self.schema_version) * float(self.updated_at), 2)

    def copy(self) -> ManualSchemaTier:
        return ManualSchemaTier(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            locale=self.locale,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            schema_version=self.schema_version,
            ratio=self.ratio,
            phone=self.phone,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_schema_tier(code: str, title: str) -> ManualSchemaTier:
    """Starts a manual schema tier in status proposed."""
    return ManualSchemaTier(
        code=code,
        title=title,
        updated_at=0,
        locale="",
        reviewer="",
        ends_at=0,
        schema_version=0,
        ratio=0.0,
        phone="",
        bytes_scanned=0,
        status=ManualSchemaTierStatus.PROPOSED,
    )


class ManualSchemaTierStep(Protocol):
    """One step of the manual schema tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualSchemaTier, value: float) -> float: ...


@dataclass
class PercentManualSchemaTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualSchemaTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualSchemaTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualSchemaTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleManualSchemaTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ManualSchemaTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualSchemaTierBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ManualSchemaTier, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredManualSchemaTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualSchemaTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualSchemaTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualSchemaTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualSchemaTierEngine:
    """Runs the manual schema tier steps in order and keeps a trace of each."""

    steps: list[ManualSchemaTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualSchemaTier) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualSchemaTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_schema_tier_engine() -> ManualSchemaTierEngine:
    return ManualSchemaTierEngine(
        steps=[PercentManualSchemaTierAdjuster(percent=-12.4), CapManualSchemaTierAdjuster(cap=37151.0), LocaleManualSchemaTierAdjuster(factors={"retail": 1.02, "east": 1.11, "central": 0.86}), ManualSchemaTierBytesScannedOffsetAdjuster(weight=1.82), TieredManualSchemaTierAdjuster(bounds=[539.0, 3703.0, 6183.0, 7864.0], rates=[1.11, 1.08, 0.87, 1.1]), MinimumManualSchemaTierAdjuster(minimum=31.0)],
        trace=[],
        floor=3.3,
        ceiling=75938.4,
    )


@dataclass
class ManualSchemaTierView:
    """How screens and exports show a manual schema tier."""

    code: str
    title: str
    updated_at_text: str
    locale: str
    reviewer_text: str
    ends_at: str
    schema_version: str
    ratio_text: str
    phone: str
    bytes_scanned: str
    status_label: str


def to_manual_schema_tier_view(item: ManualSchemaTier) -> ManualSchemaTierView:
    return ManualSchemaTierView(
        code=item.code,
        title=item.title,
        updated_at_text=str(item.updated_at),
        locale=item.locale,
        reviewer_text=item.reviewer,
        ends_at=str(item.ends_at),
        schema_version=str(item.schema_version),
        ratio_text=format(item.ratio, ".2f"),
        phone=item.phone,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_manual_schema_tier_views(items: list[ManualSchemaTier]) -> list[ManualSchemaTierView]:
    views: list[ManualSchemaTierView] = []
    for item in items:
        views.append(to_manual_schema_tier_view(item))
    return views


def sum_manual_schema_tier_view(view: ManualSchemaTierView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_ends_at = int(view.ends_at)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_updated_at) + float(parsed_ends_at) + float(parsed_schema_version)


@dataclass
class ManualSchemaTierReport:
    """Totals of manual schema tiers by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_manual_schema_tier_report(
    title: str,
    items: list[ManualSchemaTier],
    clock: Clock,
) -> ManualSchemaTierReport:
    groups: dict[str, list[ManualSchemaTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualSchemaTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ManualSchemaTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_manual_schema_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-schema-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_schema_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_schema_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70440.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70440.0:
            break
        spent += amount
        accepted += 1
    return accepted
