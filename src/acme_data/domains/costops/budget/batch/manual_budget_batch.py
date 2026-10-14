"""Manual budget batches: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.cost_mapping.seasonal_query_cost_mapping import (
    SeasonalQueryCostMapping,
    normalize_seasonal_query_cost_mapping_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualBudgetBatchStatus(StrEnum):
    """Where a manual budget batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualBudgetBatch:
    """A manual budget batch as the budget team keeps it."""

    code: str
    title: str
    weight: float
    null_ratio: float
    drift: float
    contact_email: str
    locale: str
    channel: str
    approved: bool
    status: ManualBudgetBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBudgetBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualBudgetBatchStatus) -> bool:
        match self.status:
            case ManualBudgetBatchStatus.REQUESTED:
                match next_:
                    case ManualBudgetBatchStatus.REVOKED | ManualBudgetBatchStatus.EXPIRED:
                        return True
                return False
            case ManualBudgetBatchStatus.GRANTED:
                return next_ == ManualBudgetBatchStatus.REVOKED or next_ == ManualBudgetBatchStatus.EXPIRED
            case ManualBudgetBatchStatus.REVOKED:
                return next_ == ManualBudgetBatchStatus.EXPIRED
        return False

    def move_to(self, next_: ManualBudgetBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual budget batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual budget batch'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.null_ratio - self.drift, 2)

    def copy(self) -> ManualBudgetBatch:
        return ManualBudgetBatch(
            code=self.code,
            title=self.title,
            weight=self.weight,
            null_ratio=self.null_ratio,
            drift=self.drift,
            contact_email=self.contact_email,
            locale=self.locale,
            channel=self.channel,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_budget_batch(code: str, title: str) -> ManualBudgetBatch:
    """Starts a manual budget batch in status requested."""
    return ManualBudgetBatch(
        code=code,
        title=title,
        weight=0.0,
        null_ratio=0.0,
        drift=0.0,
        contact_email="",
        locale="",
        channel="",
        approved=False,
        status=ManualBudgetBatchStatus.REQUESTED,
    )


class ManualBudgetBatchRule(Protocol):
    """A rule a manual budget batch must pass. Check returns its problems, or none."""

    def check(self, item: ManualBudgetBatch) -> list[str]: ...


@dataclass
class ManualBudgetBatchNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualBudgetBatch) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ManualBudgetBatchRequiredCodeRule:
    message: str

    def check(self, item: ManualBudgetBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBudgetBatchRequiredTitleRule:
    message: str

    def check(self, item: ManualBudgetBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBudgetBatchRequiredContactEmailRule:
    message: str

    def check(self, item: ManualBudgetBatch) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBudgetBatchAllowedChannelRule:
    allowed: list[str]

    def check(self, item: ManualBudgetBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is below minimum"]
        return []


@dataclass
class ManualBudgetBatchRequiredLocaleRule:
    message: str

    def check(self, item: ManualBudgetBatch) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBudgetBatchValidator:
    """Runs every rule of a manual budget batch."""

    rules: list[ManualBudgetBatchRule]

    def validate(self, item: ManualBudgetBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualBudgetBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBudgetBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_budget_batch_validator() -> ManualBudgetBatchValidator:
    return ManualBudgetBatchValidator(
        rules=[ManualBudgetBatchNullRatioRangeRule(min=0.8, max=1515.6), ManualBudgetBatchRequiredCodeRule(message="manual budget batch needs an entry"), ManualBudgetBatchRequiredTitleRule(message="manual budget batch needs an entry"), ManualBudgetBatchRequiredContactEmailRule(message="manual budget batch needs a value"), ManualBudgetBatchAllowedChannelRule(allowed=["default", "fallback", "manual"]), ManualBudgetBatchRequiredLocaleRule(message="manual budget batch needs a value")],
    )


class ManualBudgetBatchModifier(Protocol):
    """One step of the manual budget batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBudgetBatch, value: float) -> float: ...


@dataclass
class MinimumManualBudgetBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualBudgetBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleManualBudgetBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ManualBudgetBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualBudgetBatchWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ManualBudgetBatch, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredManualBudgetBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualBudgetBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualBudgetBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualBudgetBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualBudgetBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualBudgetBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualBudgetBatchEngine:
    """Runs the manual budget batch steps in order and keeps a trace of each."""

    steps: list[ManualBudgetBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualBudgetBatch) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[ManualBudgetBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_budget_batch_engine(flags: Registry) -> ManualBudgetBatchEngine:
    return ManualBudgetBatchEngine(
        steps=[MinimumManualBudgetBatchAdjuster(minimum=48.6), LocaleManualBudgetBatchAdjuster(factors={"online": 1.01, "central": 0.76}), ManualBudgetBatchWeightOffsetAdjuster(weight=1.8), TieredManualBudgetBatchAdjuster(bounds=[3442.0, 5095.0], rates=[0.83, 1.05]), CapManualBudgetBatchAdjuster(cap=16110.0), FlaggedManualBudgetBatchAdjuster(flags=flags, flag="manual-budget-batch-adaptive", percent=-4.7)],
        trace=[],
        floor=0.7,
        ceiling=90944.3,
    )


@dataclass
class ManualBudgetBatchView:
    """How screens and exports show a manual budget batch."""

    code: str
    title_text: str
    weight: str
    null_ratio: str
    drift: str
    contact_email: str
    locale: str
    channel: str
    approved_text: str
    status_label: str


def to_manual_budget_batch_view(item: ManualBudgetBatch) -> ManualBudgetBatchView:
    return ManualBudgetBatchView(
        code=item.code,
        title_text=truncate(item.title, 40),
        weight=format(item.weight, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        drift=format(item.drift, ".2f"),
        contact_email=truncate(item.contact_email, 64),
        locale=truncate(item.locale, 40),
        channel=item.channel,
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_budget_batch_views(items: list[ManualBudgetBatch]) -> list[ManualBudgetBatchView]:
    views: list[ManualBudgetBatchView] = []
    for item in items:
        views.append(to_manual_budget_batch_view(item))
    return views


def sum_manual_budget_batch_view(view: ManualBudgetBatchView) -> float:
    parsed_weight = float(view.weight)
    parsed_null_ratio = float(view.null_ratio)
    parsed_drift = float(view.drift)
    return parsed_weight + parsed_null_ratio + parsed_drift


@dataclass
class ManualBudgetBatchReport:
    """Totals of manual budget batches by locale."""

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


def build_manual_budget_batch_report(
    title: str,
    items: list[ManualBudgetBatch],
    clock: Clock,
) -> ManualBudgetBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualBudgetBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_budget_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_budget_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_seasonal_query_cost_mappings_for_batch(items: list[SeasonalQueryCostMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_manual_budget_batches_from_mapping(items: list[SeasonalQueryCostMapping]) -> list[ManualBudgetBatch]:
    out: list[ManualBudgetBatch] = []
    for item in items:
        derived = new_manual_budget_batch(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_manual_budget_batch(item: ManualBudgetBatch) -> str:
    return normalize_seasonal_query_cost_mapping_code(item.code)
