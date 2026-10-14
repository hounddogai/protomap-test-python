"""Legacy analysis entries: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.record_item.batched_metric_record import (
    BatchedMetricRecord,
    batched_metric_record_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyAnalysisEntryStatus(StrEnum):
    """Where a legacy analysis entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyAnalysisEntry:
    """One legacy analysis entry, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    contact_email: str
    retries: int
    score: float
    maximum: float
    approved: bool
    channel: str
    weight: float
    status: LegacyAnalysisEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAnalysisEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyAnalysisEntryStatus) -> bool:
        match self.status:
            case LegacyAnalysisEntryStatus.PLANNED:
                match next_:
                    case LegacyAnalysisEntryStatus.SCHEDULED | LegacyAnalysisEntryStatus.COMPLETED:
                        return True
                return False
            case LegacyAnalysisEntryStatus.SCHEDULED:
                match next_:
                    case LegacyAnalysisEntryStatus.CANCELLED:
                        return True
                return False
            case LegacyAnalysisEntryStatus.IN_PROGRESS:
                match next_:
                    case LegacyAnalysisEntryStatus.COMPLETED:
                        return True
                return False
            case LegacyAnalysisEntryStatus.COMPLETED:
                return next_ == LegacyAnalysisEntryStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyAnalysisEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy analysis entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy analysis entry'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.score * float(self.retries), 2)

    def copy(self) -> LegacyAnalysisEntry:
        return LegacyAnalysisEntry(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            contact_email=self.contact_email,
            retries=self.retries,
            score=self.score,
            maximum=self.maximum,
            approved=self.approved,
            channel=self.channel,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_analysis_entry(code: str, name: str) -> LegacyAnalysisEntry:
    """Starts a legacy analysis entry in status planned."""
    return LegacyAnalysisEntry(
        code=code,
        name=name,
        sequence=0,
        contact_email="",
        retries=0,
        score=0.0,
        maximum=0.0,
        approved=False,
        channel="",
        weight=0.0,
        status=LegacyAnalysisEntryStatus.PLANNED,
    )


class LegacyAnalysisEntryRule(Protocol):
    """A rule a legacy analysis entry must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAnalysisEntry) -> list[str]: ...


@dataclass
class LegacyAnalysisEntryRequiredNameRule:
    message: str

    def check(self, item: LegacyAnalysisEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAnalysisEntryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyAnalysisEntry) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyAnalysisEntryCodeLengthRule:
    max_length: int

    def check(self, item: LegacyAnalysisEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAnalysisEntryValidator:
    """Runs every rule of a legacy analysis entry."""

    rules: list[LegacyAnalysisEntryRule]

    def validate(self, item: LegacyAnalysisEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyAnalysisEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAnalysisEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_analysis_entry_validator() -> LegacyAnalysisEntryValidator:
    return LegacyAnalysisEntryValidator(
        rules=[LegacyAnalysisEntryRequiredNameRule(message="legacy analysis entry needs this field"), LegacyAnalysisEntryRetriesRangeRule(min=80, max=1000), LegacyAnalysisEntryCodeLengthRule(max_length=80)],
    )


class LegacyAnalysisEntryModifier(Protocol):
    """One step of the legacy analysis entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAnalysisEntry, value: float) -> float: ...


@dataclass
class RoundingLegacyAnalysisEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyAnalysisEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyAnalysisEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyAnalysisEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyAnalysisEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyAnalysisEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyAnalysisEntryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: LegacyAnalysisEntry, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class LegacyAnalysisEntryEngine:
    """Runs the legacy analysis entry steps in order and keeps a trace of each."""

    steps: list[LegacyAnalysisEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyAnalysisEntry) -> float:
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

    def evaluate_all(self, items: list[LegacyAnalysisEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_analysis_entry_engine() -> LegacyAnalysisEntryEngine:
    return LegacyAnalysisEntryEngine(
        steps=[RoundingLegacyAnalysisEntryAdjuster(step=0.25), CapLegacyAnalysisEntryAdjuster(cap=25256.0), PercentLegacyAnalysisEntryAdjuster(percent=-6.1), LegacyAnalysisEntryWeightOffsetAdjuster(weight=1.6)],
        trace=[],
        floor=3.3,
        ceiling=94258.5,
    )


@dataclass
class LegacyAnalysisEntryView:
    """How screens and exports show a legacy analysis entry."""

    code: str
    name_text: str
    sequence: str
    contact_email_text: str
    retries: str
    score: str
    maximum: str
    approved: str
    channel: str
    weight: str
    status_label: str


def to_legacy_analysis_entry_view(item: LegacyAnalysisEntry) -> LegacyAnalysisEntryView:
    return LegacyAnalysisEntryView(
        code=item.code,
        name_text=item.name,
        sequence=str(item.sequence),
        contact_email_text=item.contact_email,
        retries=str(item.retries),
        score=format(item.score, ".2f"),
        maximum=format(item.maximum, ".2f"),
        approved=f"{item.approved}",
        channel=item.channel,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_analysis_entry_views(items: list[LegacyAnalysisEntry]) -> list[LegacyAnalysisEntryView]:
    views: list[LegacyAnalysisEntryView] = []
    for item in items:
        views.append(to_legacy_analysis_entry_view(item))
    return views


def sum_legacy_analysis_entry_view(view: LegacyAnalysisEntryView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_retries = int(view.retries)
    parsed_score = float(view.score)
    return float(parsed_sequence) + float(parsed_retries) + parsed_score


@dataclass
class LegacyAnalysisEntryReport:
    """Totals of legacy analysis entries by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_legacy_analysis_entry_report(
    title: str,
    items: list[LegacyAnalysisEntry],
    clock: Clock,
) -> LegacyAnalysisEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyAnalysisEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_analysis_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-analysis-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_analysis_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50251.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50251.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_metric_records_for_entry(items: list[BatchedMetricRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_legacy_analysis_entries_from_record(items: list[BatchedMetricRecord]) -> list[LegacyAnalysisEntry]:
    out: list[LegacyAnalysisEntry] = []
    for item in items:
        derived = new_legacy_analysis_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_legacy_analysis_entry(item: LegacyAnalysisEntry) -> str:
    return batched_metric_record_bucket(item.net_exposure())
