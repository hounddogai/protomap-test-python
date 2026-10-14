"""Scheduled analysis batches: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.agreement.legacy_variant_agreement import LegacyVariantAgreement
from acme_data.domains.experimentation.variant.agreement.manual_variant_cycle import (
    normalize_manual_variant_cycle_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledAnalysisBatchStatus(StrEnum):
    """Where a scheduled analysis batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledAnalysisBatch:
    """A scheduled analysis batch. Its code is unique within a tenant."""

    code: str
    title: str
    starts_at: int
    column: str
    schema_version: int
    dataset_id: str
    status: ScheduledAnalysisBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAnalysisBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAnalysisBatchStatus) -> bool:
        match self.status:
            case ScheduledAnalysisBatchStatus.REQUESTED:
                return next_ == ScheduledAnalysisBatchStatus.EXPIRED
            case ScheduledAnalysisBatchStatus.GRANTED:
                return next_ == ScheduledAnalysisBatchStatus.REVOKED or next_ == ScheduledAnalysisBatchStatus.EXPIRED
            case ScheduledAnalysisBatchStatus.REVOKED:
                match next_:
                    case ScheduledAnalysisBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledAnalysisBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled analysis batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'scheduled analysis batch'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.schema_version) + float(self.starts_at), 2)

    def copy(self) -> ScheduledAnalysisBatch:
        return ScheduledAnalysisBatch(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            column=self.column,
            schema_version=self.schema_version,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_analysis_batch(code: str, title: str) -> ScheduledAnalysisBatch:
    """Starts a scheduled analysis batch in status requested."""
    return ScheduledAnalysisBatch(
        code=code,
        title=title,
        starts_at=0,
        column="",
        schema_version=0,
        dataset_id="",
        status=ScheduledAnalysisBatchStatus.REQUESTED,
    )


class ScheduledAnalysisBatchRule(Protocol):
    """A rule a scheduled analysis batch must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAnalysisBatch) -> list[str]: ...


@dataclass
class ScheduledAnalysisBatchRequiredCodeRule:
    message: str

    def check(self, item: ScheduledAnalysisBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAnalysisBatchCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisBatchCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledAnalysisBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledAnalysisBatchRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduledAnalysisBatch) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAnalysisBatchRequiredTitleRule:
    message: str

    def check(self, item: ScheduledAnalysisBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAnalysisBatchRequiredColumnRule:
    message: str

    def check(self, item: ScheduledAnalysisBatch) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAnalysisBatchValidator:
    """Runs every rule of a scheduled analysis batch."""

    rules: list[ScheduledAnalysisBatchRule]

    def validate(self, item: ScheduledAnalysisBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledAnalysisBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAnalysisBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_analysis_batch_validator() -> ScheduledAnalysisBatchValidator:
    return ScheduledAnalysisBatchValidator(
        rules=[ScheduledAnalysisBatchRequiredCodeRule(message="scheduled analysis batch needs an entry"), ScheduledAnalysisBatchCodeLengthRule(max_length=64), ScheduledAnalysisBatchCodePrefixRule(prefix="REF"), ScheduledAnalysisBatchRequiredDatasetIdRule(message="scheduled analysis batch needs an entry"), ScheduledAnalysisBatchRequiredTitleRule(message="scheduled analysis batch needs an entry"), ScheduledAnalysisBatchRequiredColumnRule(message="scheduled analysis batch needs a value")],
    )


class ScheduledAnalysisBatchFactor(Protocol):
    """One step of the scheduled analysis batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledAnalysisBatch, value: float) -> float: ...


@dataclass
class MinimumScheduledAnalysisBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledAnalysisBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledAnalysisBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledAnalysisBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledAnalysisBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledAnalysisBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledAnalysisBatchEngine:
    """Runs the scheduled analysis batch steps in order and keeps a trace of each."""

    steps: list[ScheduledAnalysisBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledAnalysisBatch) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledAnalysisBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_analysis_batch_engine() -> ScheduledAnalysisBatchEngine:
    return ScheduledAnalysisBatchEngine(
        steps=[MinimumScheduledAnalysisBatchAdjuster(minimum=25.1), PercentScheduledAnalysisBatchAdjuster(percent=13.7), RoundingScheduledAnalysisBatchAdjuster(step=0.1)],
        trace=[],
        floor=4.2,
        ceiling=79600.4,
    )


@dataclass
class ScheduledAnalysisBatchReport:
    """Totals of scheduled analysis batches by title."""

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


def build_scheduled_analysis_batch_report(
    title: str,
    items: list[ScheduledAnalysisBatch],
    clock: Clock,
) -> ScheduledAnalysisBatchReport:
    groups: dict[str, list[ScheduledAnalysisBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledAnalysisBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return ScheduledAnalysisBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_analysis_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_analysis_batch_code(code: str) -> str:
    """Puts a scheduled analysis batch code in its canonical SAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAB-"):
        return clean
    return f"SAB-{clean.replace(' ', '-')}"


def probe_scheduled_analysis_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-analysis-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_variant_agreements_for_batch(items: list[LegacyVariantAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_scheduled_analysis_batches_from_agreement(
    items: list[LegacyVariantAgreement],
) -> list[ScheduledAnalysisBatch]:
    out: list[ScheduledAnalysisBatch] = []
    for item in items:
        derived = new_scheduled_analysis_batch(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_scheduled_analysis_batch(item: ScheduledAnalysisBatch) -> str:
    return normalize_manual_variant_cycle_code(item.code)
