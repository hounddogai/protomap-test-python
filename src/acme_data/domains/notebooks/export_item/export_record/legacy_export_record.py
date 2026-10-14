"""Legacy export records: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyExportRecordStatus(StrEnum):
    """Where a legacy export record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyExportRecord:
    """A legacy export record as the export team keeps it."""

    code: str
    title: str
    region: str
    ceiling: float
    sequence: int
    attempts: int
    sample_rate: float
    status: LegacyExportRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExportRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyExportRecordStatus) -> bool:
        match self.status:
            case LegacyExportRecordStatus.OPEN:
                return next_ == LegacyExportRecordStatus.ARCHIVED
            case LegacyExportRecordStatus.IN_REVIEW:
                match next_:
                    case LegacyExportRecordStatus.REOPENED:
                        return True
                return False
            case LegacyExportRecordStatus.RESOLVED:
                match next_:
                    case LegacyExportRecordStatus.REOPENED:
                        return True
                return False
            case LegacyExportRecordStatus.REOPENED:
                return next_ == LegacyExportRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyExportRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy export record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy export record'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.attempts) * float(self.sequence), 2)

    def copy(self) -> LegacyExportRecord:
        return LegacyExportRecord(
            code=self.code,
            title=self.title,
            region=self.region,
            ceiling=self.ceiling,
            sequence=self.sequence,
            attempts=self.attempts,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_export_record(code: str, title: str) -> LegacyExportRecord:
    """Starts a legacy export record in status open."""
    return LegacyExportRecord(
        code=code,
        title=title,
        region="",
        ceiling=0.0,
        sequence=0,
        attempts=0,
        sample_rate=0.0,
        status=LegacyExportRecordStatus.OPEN,
    )


class LegacyExportRecordRule(Protocol):
    """A rule a legacy export record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExportRecord) -> list[str]: ...


@dataclass
class LegacyExportRecordSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExportRecord) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyExportRecordRegionLengthRule:
    max_length: int

    def check(self, item: LegacyExportRecord) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExportRecordTitleLengthRule:
    max_length: int

    def check(self, item: LegacyExportRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExportRecordRequiredRegionRule:
    message: str

    def check(self, item: LegacyExportRecord) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExportRecordAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExportRecord) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyExportRecordValidator:
    """Runs every rule of a legacy export record."""

    rules: list[LegacyExportRecordRule]

    def validate(self, item: LegacyExportRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExportRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExportRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_export_record_validator() -> LegacyExportRecordValidator:
    return LegacyExportRecordValidator(
        rules=[LegacyExportRecordSequenceRangeRule(min=80, max=3600), LegacyExportRecordRegionLengthRule(max_length=255), LegacyExportRecordTitleLengthRule(max_length=64), LegacyExportRecordRequiredRegionRule(message="legacy export record needs an entry"), LegacyExportRecordAttemptsRangeRule(min=120, max=120)],
    )


class LegacyExportRecordFactor(Protocol):
    """One step of the legacy export record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExportRecord, value: float) -> float: ...


@dataclass
class PercentLegacyExportRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyExportRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacyExportRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExportRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyExportRecordCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: LegacyExportRecord, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class RegionLegacyExportRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: LegacyExportRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyExportRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyExportRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyExportRecordEngine:
    """Runs the legacy export record steps in order and keeps a trace of each."""

    steps: list[LegacyExportRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyExportRecord) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyExportRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_export_record_engine(flags: Registry) -> LegacyExportRecordEngine:
    return LegacyExportRecordEngine(
        steps=[PercentLegacyExportRecordAdjuster(percent=-24.4), FlaggedLegacyExportRecordAdjuster(flags=flags, flag="legacy-export-record-strict", percent=-3.3), LegacyExportRecordCeilingOffsetAdjuster(weight=0.19), RegionLegacyExportRecordAdjuster(factors={"north": 1.09, "east": 0.89}), RoundingLegacyExportRecordAdjuster(step=5.0)],
        trace=[],
        floor=0.2,
        ceiling=5926.4,
    )


@dataclass
class LegacyExportRecordView:
    """How screens and exports show a legacy export record."""

    code: str
    title: str
    region: str
    ceiling_text: str
    sequence: str
    attempts: str
    sample_rate: str
    status_label: str


def to_legacy_export_record_view(item: LegacyExportRecord) -> LegacyExportRecordView:
    return LegacyExportRecordView(
        code=truncate(item.code, 120),
        title=item.title,
        region=truncate(item.region, 40),
        ceiling_text=format(item.ceiling, ".2f"),
        sequence=str(item.sequence),
        attempts=str(item.attempts),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_export_record_views(items: list[LegacyExportRecord]) -> list[LegacyExportRecordView]:
    views: list[LegacyExportRecordView] = []
    for item in items:
        views.append(to_legacy_export_record_view(item))
    return views


def sum_legacy_export_record_view(view: LegacyExportRecordView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_sequence = int(view.sequence)
    parsed_attempts = int(view.attempts)
    return parsed_ceiling + float(parsed_sequence) + float(parsed_attempts)


@dataclass
class LegacyExportRecordReport:
    """Totals of legacy export records by region."""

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


def build_legacy_export_record_report(
    title: str,
    items: list[LegacyExportRecord],
    clock: Clock,
) -> LegacyExportRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyExportRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_export_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_legacy_export_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-export-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_export_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_legacy_export_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
