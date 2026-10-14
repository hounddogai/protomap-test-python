"""Evaluation entries: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollup.global_rollback_cycle import global_rollback_cycle_weight
from acme_data.domains.mlops.rollback.rollup.primary_rollback_rollup import PrimaryRollbackRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class EvaluationEntryStatus(StrEnum):
    """Where a evaluation entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class EvaluationEntry:
    """A evaluation entry. Its code is unique within a tenant."""

    code: str
    label: str
    attributes: dict[str, str]
    ceiling: float
    phone: str
    source: str
    starts_at: int
    watermark: int
    contact_email: str
    minimum: float
    status: EvaluationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: EvaluationEntryStatus) -> bool:
        match self.status:
            case EvaluationEntryStatus.IDLE:
                match next_:
                    case EvaluationEntryStatus.READY | EvaluationEntryStatus.STOPPED:
                        return True
                return False
            case EvaluationEntryStatus.WARMING:
                return next_ == EvaluationEntryStatus.STOPPED
            case EvaluationEntryStatus.READY:
                return next_ == EvaluationEntryStatus.STOPPED
            case EvaluationEntryStatus.DRAINING:
                match next_:
                    case EvaluationEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'evaluation entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(self.ceiling + float(self.starts_at), 2)

    def copy(self) -> EvaluationEntry:
        return EvaluationEntry(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            ceiling=self.ceiling,
            phone=self.phone,
            source=self.source,
            starts_at=self.starts_at,
            watermark=self.watermark,
            contact_email=self.contact_email,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_evaluation_entry(code: str, label: str) -> EvaluationEntry:
    """Starts a evaluation entry in status idle."""
    return EvaluationEntry(
        code=code,
        label=label,
        attributes={},
        ceiling=0.0,
        phone="",
        source="",
        starts_at=0,
        watermark=0,
        contact_email="",
        minimum=0.0,
        status=EvaluationEntryStatus.IDLE,
    )


class EvaluationEntryRule(Protocol):
    """A rule a evaluation entry must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationEntry) -> list[str]: ...


@dataclass
class EvaluationEntryMinimumRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationEntry) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class EvaluationEntrySourceLengthRule:
    max_length: int

    def check(self, item: EvaluationEntry) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationEntryAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: EvaluationEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is not allowed"]
        return []


@dataclass
class EvaluationEntryValidator:
    """Runs every rule of a evaluation entry."""

    rules: list[EvaluationEntryRule]

    def validate(self, item: EvaluationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_entry_validator() -> EvaluationEntryValidator:
    return EvaluationEntryValidator(
        rules=[EvaluationEntryMinimumRangeRule(min=9.2, max=1694.5), EvaluationEntrySourceLengthRule(max_length=120), EvaluationEntryAllowedPhoneRule(allowed=[])],
    )


class EvaluationEntryStep(Protocol):
    """One step of the evaluation entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationEntry, value: float) -> float: ...


@dataclass
class TieredEvaluationEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapEvaluationEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumEvaluationEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class EvaluationEntryEngine:
    """Runs the evaluation entry steps in order and keeps a trace of each."""

    steps: list[EvaluationEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationEntry) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_entry_engine() -> EvaluationEntryEngine:
    return EvaluationEntryEngine(
        steps=[TieredEvaluationEntryAdjuster(bounds=[3320.0, 5190.0, 7072.0], rates=[1.12, 1.18, 0.84]), CapEvaluationEntryAdjuster(cap=39419.0), MinimumEvaluationEntryAdjuster(minimum=25.4)],
        trace=[],
        floor=1.2,
        ceiling=96298.3,
    )


@dataclass
class EvaluationEntryView:
    """How screens and exports show a evaluation entry."""

    code_text: str
    label_text: str
    ceiling: str
    phone_text: str
    source: str
    starts_at: str
    watermark_text: str
    contact_email: str
    minimum: str
    status_label: str


def to_evaluation_entry_view(item: EvaluationEntry) -> EvaluationEntryView:
    return EvaluationEntryView(
        code_text=item.code,
        label_text=item.label,
        ceiling=format(item.ceiling, ".2f"),
        phone_text=item.phone,
        source=item.source,
        starts_at=str(item.starts_at),
        watermark_text=str(item.watermark),
        contact_email=truncate(item.contact_email, 40),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_entry_views(items: list[EvaluationEntry]) -> list[EvaluationEntryView]:
    views: list[EvaluationEntryView] = []
    for item in items:
        views.append(to_evaluation_entry_view(item))
    return views


def sum_evaluation_entry_view(view: EvaluationEntryView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_starts_at = int(view.starts_at)
    parsed_watermark = int(view.watermark_text)
    return parsed_ceiling + float(parsed_starts_at) + float(parsed_watermark)


@dataclass
class EvaluationEntryReport:
    """Totals of evaluation entries by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_evaluation_entry_report(title: str, items: list[EvaluationEntry], clock: Clock) -> EvaluationEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_evaluation_entry(score: float) -> str:
    """Names the band a evaluation entry score falls in."""
    if score < 2.2:
        return "elevated"
    if score < 84.3:
        return "critical"
    if score < 92.7:
        return "low"
    return "high"


def evaluation_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def evaluation_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34084.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34084.0:
            break
        spent += amount
        accepted += 1
    return accepted


def evaluation_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_rollback_rollups_for_entry(items: list[PrimaryRollbackRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_evaluation_entries_from_rollup(items: list[PrimaryRollbackRollup]) -> list[EvaluationEntry]:
    out: list[EvaluationEntry] = []
    for item in items:
        derived = new_evaluation_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_evaluation_entry(item: EvaluationEntry) -> float:
    return global_rollback_cycle_weight(8, True)
