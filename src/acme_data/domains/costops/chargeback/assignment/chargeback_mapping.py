"""Chargeback mappings: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.policy.chargeback_policy import ChargebackPolicy
from acme_data.domains.costops.chargeback.policy.global_chargeback_exception import (
    global_chargeback_exception_weight,
)
from acme_data.domains.costops.idle_cluster.fallback_cluster_window.primary_idle_cluster_window import (
    PrimaryIdleClusterWindow,
    primary_idle_cluster_window_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackMappingStatus(StrEnum):
    """Where a chargeback mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackMapping:
    """One chargeback mapping, with what the planners need to act on it."""

    code: str
    label: str
    null_ratio: float
    sequence: int
    dataset_id: str
    amount: float
    summary: str
    status: ChargebackMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackMappingStatus) -> bool:
        match self.status:
            case ChargebackMappingStatus.REQUESTED:
                match next_:
                    case ChargebackMappingStatus.EXPIRED:
                        return True
                return False
            case ChargebackMappingStatus.GRANTED:
                return next_ == ChargebackMappingStatus.REVOKED or next_ == ChargebackMappingStatus.EXPIRED
            case ChargebackMappingStatus.REVOKED:
                return next_ == ChargebackMappingStatus.EXPIRED
        return False

    def move_to(self, next_: ChargebackMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(self.amount + self.null_ratio, 2)

    def copy(self) -> ChargebackMapping:
        return ChargebackMapping(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            amount=self.amount,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_mapping(code: str, label: str) -> ChargebackMapping:
    """Starts a chargeback mapping in status requested."""
    return ChargebackMapping(
        code=code,
        label=label,
        null_ratio=0.0,
        sequence=0,
        dataset_id="",
        amount=0.0,
        summary="",
        status=ChargebackMappingStatus.REQUESTED,
    )


class ChargebackMappingRule(Protocol):
    """A rule a chargeback mapping must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackMapping) -> list[str]: ...


@dataclass
class ChargebackMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class ChargebackMappingRequiredSummaryRule:
    message: str

    def check(self, item: ChargebackMapping) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackMappingSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackMapping) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackMappingValidator:
    """Runs every rule of a chargeback mapping."""

    rules: list[ChargebackMappingRule]

    def validate(self, item: ChargebackMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_mapping_validator() -> ChargebackMappingValidator:
    return ChargebackMappingValidator(
        rules=[ChargebackMappingAllowedCodeRule(allowed=[]), ChargebackMappingRequiredSummaryRule(message="chargeback mapping needs this field"), ChargebackMappingSequenceRangeRule(min=32, max=80)],
    )


class ChargebackMappingModifier(Protocol):
    """One step of the chargeback mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackMapping, value: float) -> float: ...


@dataclass
class FlaggedChargebackMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumChargebackMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentChargebackMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelChargebackMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ChargebackMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackMappingEngine:
    """Runs the chargeback mapping steps in order and keeps a trace of each."""

    steps: list[ChargebackMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackMapping) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ChargebackMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_mapping_engine(flags: Registry) -> ChargebackMappingEngine:
    return ChargebackMappingEngine(
        steps=[FlaggedChargebackMappingAdjuster(flags=flags, flag="chargeback-mapping-global", percent=-5.0), MinimumChargebackMappingAdjuster(minimum=7.4), PercentChargebackMappingAdjuster(percent=5.4), LabelChargebackMappingAdjuster(factors={"south": 1.34})],
        trace=[],
        floor=4.1,
        ceiling=36886.5,
    )


@dataclass
class ChargebackMappingView:
    """How screens and exports show a chargeback mapping."""

    code_text: str
    label_text: str
    null_ratio_text: str
    sequence: str
    dataset_id: str
    amount: str
    summary_text: str
    status_label: str


def to_chargeback_mapping_view(item: ChargebackMapping) -> ChargebackMappingView:
    return ChargebackMappingView(
        code_text=item.code,
        label_text=item.label,
        null_ratio_text=format(item.null_ratio, ".2f"),
        sequence=str(item.sequence),
        dataset_id=item.dataset_id,
        amount=format(item.amount, ".2f"),
        summary_text=truncate(item.summary, 80),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_mapping_views(items: list[ChargebackMapping]) -> list[ChargebackMappingView]:
    views: list[ChargebackMappingView] = []
    for item in items:
        views.append(to_chargeback_mapping_view(item))
    return views


def sum_chargeback_mapping_view(view: ChargebackMappingView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_sequence = int(view.sequence)
    parsed_amount = float(view.amount)
    return parsed_null_ratio + float(parsed_sequence) + parsed_amount


@dataclass
class ChargebackMappingReport:
    """Totals of chargeback mappings by label."""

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


def build_chargeback_mapping_report(
    title: str,
    items: list[ChargebackMapping],
    clock: Clock,
) -> ChargebackMappingReport:
    groups: dict[str, list[ChargebackMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ChargebackMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def chargeback_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def chargeback_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17424.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17424.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_idle_cluster_windows_for_mapping(items: list[PrimaryIdleClusterWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_chargeback_mappings_from_window(items: list[PrimaryIdleClusterWindow]) -> list[ChargebackMapping]:
    out: list[ChargebackMapping] = []
    for item in items:
        derived = new_chargeback_mapping(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_chargeback_mapping(item: ChargebackMapping) -> str:
    return primary_idle_cluster_window_bucket(item.net_exposure())


def summarize_chargeback_policies_for_mapping(items: list[ChargebackPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_chargeback_mappings_from_policy(items: list[ChargebackPolicy]) -> list[ChargebackMapping]:
    out: list[ChargebackMapping] = []
    for item in items:
        derived = new_chargeback_mapping(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_chargeback_mapping(item: ChargebackMapping) -> float:
    return global_chargeback_exception_weight(7, True)
