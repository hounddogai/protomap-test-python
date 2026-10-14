"""Seasonal warehouse credit notices: the record, its validation rules, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.quota.chargeback_manifest import classify_chargeback_manifest
from acme_data.domains.costops.chargeback.quota.chargeback_quota import ChargebackQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalWarehouseCreditNoticeStatus(StrEnum):
    """Where a seasonal warehouse credit notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalWarehouseCreditNotice:
    """The record of a seasonal warehouse credit notice and its current status."""

    code: str
    label: str
    duration_minutes: int
    owner_id: str
    region: str
    ceiling: float
    summary: str
    unit: str
    status: SeasonalWarehouseCreditNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalWarehouseCreditNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalWarehouseCreditNoticeStatus) -> bool:
        match self.status:
            case SeasonalWarehouseCreditNoticeStatus.OPEN:
                match next_:
                    case SeasonalWarehouseCreditNoticeStatus.REOPENED:
                        return True
                return False
            case SeasonalWarehouseCreditNoticeStatus.IN_REVIEW:
                match next_:
                    case SeasonalWarehouseCreditNoticeStatus.REOPENED | SeasonalWarehouseCreditNoticeStatus.ARCHIVED:
                        return True
                return False
            case SeasonalWarehouseCreditNoticeStatus.RESOLVED:
                return next_ == SeasonalWarehouseCreditNoticeStatus.REOPENED
            case SeasonalWarehouseCreditNoticeStatus.REOPENED:
                return next_ == SeasonalWarehouseCreditNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalWarehouseCreditNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal warehouse credit notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(self.ceiling * float(self.duration_minutes), 2)

    def copy(self) -> SeasonalWarehouseCreditNotice:
        return SeasonalWarehouseCreditNotice(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            region=self.region,
            ceiling=self.ceiling,
            summary=self.summary,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_warehouse_credit_notice(code: str, label: str) -> SeasonalWarehouseCreditNotice:
    """Starts a seasonal warehouse credit notice in status open."""
    return SeasonalWarehouseCreditNotice(
        code=code,
        label=label,
        duration_minutes=0,
        owner_id="",
        region="",
        ceiling=0.0,
        summary="",
        unit="",
        status=SeasonalWarehouseCreditNoticeStatus.OPEN,
    )


class SeasonalWarehouseCreditNoticeRule(Protocol):
    """A rule a seasonal warehouse credit notice must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalWarehouseCreditNotice) -> list[str]: ...


@dataclass
class SeasonalWarehouseCreditNoticeDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalWarehouseCreditNotice) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalWarehouseCreditNoticeRegionLengthRule:
    max_length: int

    def check(self, item: SeasonalWarehouseCreditNotice) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalWarehouseCreditNoticeCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalWarehouseCreditNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalWarehouseCreditNoticeValidator:
    """Runs every rule of a seasonal warehouse credit notice."""

    rules: list[SeasonalWarehouseCreditNoticeRule]

    def validate(self, item: SeasonalWarehouseCreditNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalWarehouseCreditNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalWarehouseCreditNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_warehouse_credit_notice_validator() -> SeasonalWarehouseCreditNoticeValidator:
    return SeasonalWarehouseCreditNoticeValidator(
        rules=[SeasonalWarehouseCreditNoticeDurationMinutesRangeRule(min=16, max=1000), SeasonalWarehouseCreditNoticeRegionLengthRule(max_length=120), SeasonalWarehouseCreditNoticeCodePrefixRule(prefix="Q")],
    )


class SeasonalWarehouseCreditNoticeFactor(Protocol):
    """One step of the seasonal warehouse credit notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalWarehouseCreditNotice, value: float) -> float: ...


@dataclass
class PercentSeasonalWarehouseCreditNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalWarehouseCreditNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalWarehouseCreditNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalWarehouseCreditNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSeasonalWarehouseCreditNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalWarehouseCreditNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSeasonalWarehouseCreditNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalWarehouseCreditNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalWarehouseCreditNoticeDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: SeasonalWarehouseCreditNotice, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class SeasonalWarehouseCreditNoticeEngine:
    """Runs the seasonal warehouse credit notice steps in order and keeps a trace of each."""

    steps: list[SeasonalWarehouseCreditNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalWarehouseCreditNotice) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalWarehouseCreditNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_warehouse_credit_notice_engine() -> SeasonalWarehouseCreditNoticeEngine:
    return SeasonalWarehouseCreditNoticeEngine(
        steps=[PercentSeasonalWarehouseCreditNoticeAdjuster(percent=-8.5), CapSeasonalWarehouseCreditNoticeAdjuster(cap=23834.0), RoundingSeasonalWarehouseCreditNoticeAdjuster(step=5.0), MinimumSeasonalWarehouseCreditNoticeAdjuster(minimum=4.0), SeasonalWarehouseCreditNoticeDurationMinutesOffsetAdjuster(weight=1.39)],
        trace=[],
        floor=4.5,
        ceiling=66903.5,
    )


@dataclass
class SeasonalWarehouseCreditNoticeView:
    """How screens and exports show a seasonal warehouse credit notice."""

    code_text: str
    label: str
    duration_minutes_text: str
    owner_id_text: str
    region_text: str
    ceiling: str
    summary: str
    unit: str
    status_label: str


def to_seasonal_warehouse_credit_notice_view(
    item: SeasonalWarehouseCreditNotice,
) -> SeasonalWarehouseCreditNoticeView:
    return SeasonalWarehouseCreditNoticeView(
        code_text=item.code,
        label=item.label,
        duration_minutes_text=str(item.duration_minutes),
        owner_id_text=truncate(item.owner_id, 40),
        region_text=item.region,
        ceiling=format(item.ceiling, ".2f"),
        summary=item.summary,
        unit=truncate(item.unit, 64),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_warehouse_credit_notice_views(
    items: list[SeasonalWarehouseCreditNotice],
) -> list[SeasonalWarehouseCreditNoticeView]:
    views: list[SeasonalWarehouseCreditNoticeView] = []
    for item in items:
        views.append(to_seasonal_warehouse_credit_notice_view(item))
    return views


def sum_seasonal_warehouse_credit_notice_view(view: SeasonalWarehouseCreditNoticeView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_duration_minutes) + parsed_ceiling


@dataclass
class SeasonalWarehouseCreditNoticeReport:
    """Totals of seasonal warehouse credit notices by region."""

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


def build_seasonal_warehouse_credit_notice_report(
    title: str,
    items: list[SeasonalWarehouseCreditNotice],
    clock: Clock,
) -> SeasonalWarehouseCreditNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalWarehouseCreditNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_warehouse_credit_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_seasonal_warehouse_credit_notice(score: float) -> str:
    """Names the band a seasonal warehouse credit notice score falls in."""
    if score < 1.6:
        return "high"
    if score < 11.7:
        return "minimal"
    if score < 36.8:
        return "watch"
    if score < 50.7:
        return "medium"
    return "critical"


def seasonal_warehouse_credit_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_chargeback_quotas_for_notice(items: list[ChargebackQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_seasonal_warehouse_credit_notices_from_quota(
    items: list[ChargebackQuota],
) -> list[SeasonalWarehouseCreditNotice]:
    out: list[SeasonalWarehouseCreditNotice] = []
    for item in items:
        derived = new_seasonal_warehouse_credit_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_seasonal_warehouse_credit_notice(item: SeasonalWarehouseCreditNotice) -> str:
    return classify_chargeback_manifest(item.projected_load())
