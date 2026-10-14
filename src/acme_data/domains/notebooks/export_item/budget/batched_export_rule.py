"""Batched export rules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedExportRuleStatus(StrEnum):
    """Where a batched export rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedExportRule:
    """A batched export rule as the export team keeps it."""

    code: str
    label: str
    owner_id: str
    active: bool
    partition: str
    sample_rate: float
    expires_at: int
    cost: float
    phone: str
    segment: str
    column: str
    status: BatchedExportRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExportRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedExportRuleStatus) -> bool:
        match self.status:
            case BatchedExportRuleStatus.PLANNED:
                match next_:
                    case BatchedExportRuleStatus.SCHEDULED:
                        return True
                return False
            case BatchedExportRuleStatus.SCHEDULED:
                return next_ == BatchedExportRuleStatus.IN_PROGRESS or next_ == BatchedExportRuleStatus.CANCELLED
            case BatchedExportRuleStatus.IN_PROGRESS:
                return next_ == BatchedExportRuleStatus.COMPLETED
            case BatchedExportRuleStatus.COMPLETED:
                return next_ == BatchedExportRuleStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedExportRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched export rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(self.sample_rate * self.cost, 2)

    def copy(self) -> BatchedExportRule:
        return BatchedExportRule(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            active=self.active,
            partition=self.partition,
            sample_rate=self.sample_rate,
            expires_at=self.expires_at,
            cost=self.cost,
            phone=self.phone,
            segment=self.segment,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_export_rule(code: str, label: str) -> BatchedExportRule:
    """Starts a batched export rule in status planned."""
    return BatchedExportRule(
        code=code,
        label=label,
        owner_id="",
        active=False,
        partition="",
        sample_rate=0.0,
        expires_at=0,
        cost=0.0,
        phone="",
        segment="",
        column="",
        status=BatchedExportRuleStatus.PLANNED,
    )


class BatchedExportRuleRule(Protocol):
    """A rule a batched export rule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExportRule) -> list[str]: ...


@dataclass
class BatchedExportRuleAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: BatchedExportRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is not allowed"]
        return []


@dataclass
class BatchedExportRuleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedExportRule) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class BatchedExportRuleLabelLengthRule:
    max_length: int

    def check(self, item: BatchedExportRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExportRuleCostRangeRule:
    min: float
    max: float

    def check(self, item: BatchedExportRule) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class BatchedExportRuleActiveGuardRule:
    limit: float

    def check(self, item: BatchedExportRule) -> list[str]:
        if item.active and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while active"]
        return []


@dataclass
class BatchedExportRuleValidator:
    """Runs every rule of a batched export rule."""

    rules: list[BatchedExportRuleRule]

    def validate(self, item: BatchedExportRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedExportRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExportRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_export_rule_validator() -> BatchedExportRuleValidator:
    return BatchedExportRuleValidator(
        rules=[BatchedExportRuleAllowedPhoneRule(allowed=[]), BatchedExportRuleSampleRateRangeRule(min=5.9, max=3827.6), BatchedExportRuleLabelLengthRule(max_length=255), BatchedExportRuleCostRangeRule(min=2.8, max=1561.0), BatchedExportRuleActiveGuardRule(limit=9.2)],
    )


class BatchedExportRuleModifier(Protocol):
    """One step of the batched export rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExportRule, value: float) -> float: ...


@dataclass
class BatchedExportRuleSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: BatchedExportRule, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedBatchedExportRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedExportRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentBatchedExportRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: BatchedExportRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedExportRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedExportRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedExportRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExportRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedExportRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExportRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedExportRuleEngine:
    """Runs the batched export rule steps in order and keeps a trace of each."""

    steps: list[BatchedExportRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedExportRule) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExportRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_export_rule_engine(flags: Registry) -> BatchedExportRuleEngine:
    return BatchedExportRuleEngine(
        steps=[BatchedExportRuleSampleRateOffsetAdjuster(weight=1.18), FlaggedBatchedExportRuleAdjuster(flags=flags, flag="batched-export-rule-pending", percent=-7.8), SegmentBatchedExportRuleAdjuster(factors={"south": 1.05, "north": 1.16, "online": 1.3}), RoundingBatchedExportRuleAdjuster(step=1.0), TieredBatchedExportRuleAdjuster(bounds=[1245.0, 2532.0], rates=[1.12, 0.99]), MinimumBatchedExportRuleAdjuster(minimum=30.5)],
        trace=[],
        floor=0.5,
        ceiling=38792.2,
    )


@dataclass
class BatchedExportRuleView:
    """How screens and exports show a batched export rule."""

    code: str
    label: str
    owner_id: str
    active: str
    partition: str
    sample_rate_text: str
    expires_at: str
    cost: str
    phone: str
    segment: str
    column_text: str
    status_label: str


def to_batched_export_rule_view(item: BatchedExportRule) -> BatchedExportRuleView:
    return BatchedExportRuleView(
        code=item.code,
        label=truncate(item.label, 64),
        owner_id=truncate(item.owner_id, 120),
        active=f"{item.active}",
        partition=item.partition,
        sample_rate_text=format(item.sample_rate, ".2f"),
        expires_at=str(item.expires_at),
        cost=format(item.cost, ".2f"),
        phone=item.phone,
        segment=item.segment,
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_batched_export_rule_views(items: list[BatchedExportRule]) -> list[BatchedExportRuleView]:
    views: list[BatchedExportRuleView] = []
    for item in items:
        views.append(to_batched_export_rule_view(item))
    return views


def sum_batched_export_rule_view(view: BatchedExportRuleView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_expires_at = int(view.expires_at)
    parsed_cost = float(view.cost)
    return parsed_sample_rate + float(parsed_expires_at) + parsed_cost


@dataclass
class BatchedExportRuleReport:
    """Totals of batched export rules by segment."""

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


def build_batched_export_rule_report(
    title: str,
    items: list[BatchedExportRule],
    clock: Clock,
) -> BatchedExportRuleReport:
    groups: dict[str, list[BatchedExportRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedExportRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return BatchedExportRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_export_rule_code(code: str) -> str:
    """Puts a batched export rule code in its canonical BER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BER-"):
        return clean
    return f"BER-{clean.replace(' ', '-')}"


def probe_batched_export_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-export-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_export_rule(score: float) -> str:
    """Names the band a batched export rule score falls in."""
    if score < 35.3:
        return "low"
    if score < 76.0:
        return "watch"
    if score < 77.2:
        return "ok"
    return "elevated"


def batched_export_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
