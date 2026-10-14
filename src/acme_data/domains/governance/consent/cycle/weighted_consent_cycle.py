"""Weighted consent cycles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedConsentCycleStatus(StrEnum):
    """Where a weighted consent cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedConsentCycle:
    """A weighted consent cycle as the consent team keeps it."""

    code: str
    title: str
    schema_version: int
    segment: str
    ratio: float
    timezone: str
    bytes_scanned: int
    drift: float
    status: WeightedConsentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsentCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsentCycleStatus) -> bool:
        match self.status:
            case WeightedConsentCycleStatus.CREATED:
                match next_:
                    case WeightedConsentCycleStatus.RETIRED:
                        return True
                return False
            case WeightedConsentCycleStatus.VALIDATED:
                return next_ == WeightedConsentCycleStatus.PUBLISHED
            case WeightedConsentCycleStatus.PUBLISHED:
                return next_ == WeightedConsentCycleStatus.RETIRED
        return False

    def move_to(self, next_: WeightedConsentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consent cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted consent cycle'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.drift * float(self.bytes_scanned), 2)

    def copy(self) -> WeightedConsentCycle:
        return WeightedConsentCycle(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            segment=self.segment,
            ratio=self.ratio,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_consent_cycle(code: str, title: str) -> WeightedConsentCycle:
    """Starts a weighted consent cycle in status created."""
    return WeightedConsentCycle(
        code=code,
        title=title,
        schema_version=0,
        segment="",
        ratio=0.0,
        timezone="",
        bytes_scanned=0,
        drift=0.0,
        status=WeightedConsentCycleStatus.CREATED,
    )


class WeightedConsentCycleRule(Protocol):
    """A rule a weighted consent cycle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsentCycle) -> list[str]: ...


@dataclass
class WeightedConsentCycleRequiredSegmentRule:
    message: str

    def check(self, item: WeightedConsentCycle) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsentCycleSegmentLengthRule:
    max_length: int

    def check(self, item: WeightedConsentCycle) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsentCycleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConsentCycle) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class WeightedConsentCycleCodePrefixRule:
    prefix: str

    def check(self, item: WeightedConsentCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedConsentCycleCodeLengthRule:
    max_length: int

    def check(self, item: WeightedConsentCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsentCycleTitleLengthRule:
    max_length: int

    def check(self, item: WeightedConsentCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsentCycleValidator:
    """Runs every rule of a weighted consent cycle."""

    rules: list[WeightedConsentCycleRule]

    def validate(self, item: WeightedConsentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConsentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consent_cycle_validator() -> WeightedConsentCycleValidator:
    return WeightedConsentCycleValidator(
        rules=[WeightedConsentCycleRequiredSegmentRule(message="weighted consent cycle needs an entry"), WeightedConsentCycleSegmentLengthRule(max_length=255), WeightedConsentCycleBytesScannedRangeRule(min=80, max=255), WeightedConsentCycleCodePrefixRule(prefix="X"), WeightedConsentCycleCodeLengthRule(max_length=16), WeightedConsentCycleTitleLengthRule(max_length=64)],
    )


@dataclass
class WeightedConsentCycleView:
    """How screens and exports show a weighted consent cycle."""

    code: str
    title: str
    schema_version: str
    segment: str
    ratio: str
    timezone_text: str
    bytes_scanned: str
    drift_text: str
    status_label: str


def to_weighted_consent_cycle_view(item: WeightedConsentCycle) -> WeightedConsentCycleView:
    return WeightedConsentCycleView(
        code=truncate(item.code, 80),
        title=item.title,
        schema_version=str(item.schema_version),
        segment=item.segment,
        ratio=format(item.ratio, ".2f"),
        timezone_text=truncate(item.timezone, 80),
        bytes_scanned=str(item.bytes_scanned),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consent_cycle_views(items: list[WeightedConsentCycle]) -> list[WeightedConsentCycleView]:
    views: list[WeightedConsentCycleView] = []
    for item in items:
        views.append(to_weighted_consent_cycle_view(item))
    return views


def sum_weighted_consent_cycle_view(view: WeightedConsentCycleView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_ratio = float(view.ratio)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_schema_version) + parsed_ratio + float(parsed_bytes_scanned)


@dataclass
class WeightedConsentCycleReport:
    """Totals of weighted consent cycles by segment."""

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


def build_weighted_consent_cycle_report(
    title: str,
    items: list[WeightedConsentCycle],
    clock: Clock,
) -> WeightedConsentCycleReport:
    groups: dict[str, list[WeightedConsentCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedConsentCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return WeightedConsentCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_consent_cycle(score: float) -> str:
    """Names the band a weighted consent cycle score falls in."""
    if score < 12.3:
        return "watch"
    if score < 20.7:
        return "high"
    if score < 81.0:
        return "critical"
    if score < 83.6:
        return "medium"
    return "low"


def weighted_consent_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def weighted_consent_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_weighted_consent_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
