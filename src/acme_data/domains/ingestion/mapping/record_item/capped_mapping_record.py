"""Capped mapping records: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedMappingRecordStatus(StrEnum):
    """Where a capped mapping record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedMappingRecord:
    """The record of a capped mapping record and its current status."""

    code: str
    label: str
    channel: str
    active: bool
    model_id: str
    source: str
    description: str
    checksum: str
    score: float
    status: CappedMappingRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMappingRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedMappingRecordStatus) -> bool:
        match self.status:
            case CappedMappingRecordStatus.PLANNED:
                return next_ == CappedMappingRecordStatus.IN_PROGRESS
            case CappedMappingRecordStatus.SCHEDULED:
                match next_:
                    case CappedMappingRecordStatus.IN_PROGRESS | CappedMappingRecordStatus.CANCELLED:
                        return True
                return False
            case CappedMappingRecordStatus.IN_PROGRESS:
                return next_ == CappedMappingRecordStatus.COMPLETED or next_ == CappedMappingRecordStatus.CANCELLED
            case CappedMappingRecordStatus.COMPLETED:
                match next_:
                    case CappedMappingRecordStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedMappingRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped mapping record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped mapping record'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> CappedMappingRecord:
        return CappedMappingRecord(
            code=self.code,
            label=self.label,
            channel=self.channel,
            active=self.active,
            model_id=self.model_id,
            source=self.source,
            description=self.description,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_mapping_record(code: str, label: str) -> CappedMappingRecord:
    """Starts a capped mapping record in status planned."""
    return CappedMappingRecord(
        code=code,
        label=label,
        channel="",
        active=False,
        model_id="",
        source="",
        description="",
        checksum="",
        score=0.0,
        status=CappedMappingRecordStatus.PLANNED,
    )


class CappedMappingRecordRule(Protocol):
    """A rule a capped mapping record must pass. Check returns its problems, or none."""

    def check(self, item: CappedMappingRecord) -> list[str]: ...


@dataclass
class CappedMappingRecordRequiredCodeRule:
    message: str

    def check(self, item: CappedMappingRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMappingRecordAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: CappedMappingRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is stale"]
        return []


@dataclass
class CappedMappingRecordLabelLengthRule:
    max_length: int

    def check(self, item: CappedMappingRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMappingRecordValidator:
    """Runs every rule of a capped mapping record."""

    rules: list[CappedMappingRecordRule]

    def validate(self, item: CappedMappingRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedMappingRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMappingRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_mapping_record_validator() -> CappedMappingRecordValidator:
    return CappedMappingRecordValidator(
        rules=[CappedMappingRecordRequiredCodeRule(message="capped mapping record needs a value"), CappedMappingRecordAllowedDescriptionRule(allowed=["strict"]), CappedMappingRecordLabelLengthRule(max_length=16)],
    )


@dataclass
class CappedMappingRecordView:
    """How screens and exports show a capped mapping record."""

    code: str
    label: str
    channel: str
    active: str
    model_id: str
    source_text: str
    description_text: str
    checksum: str
    score_text: str
    status_label: str


def to_capped_mapping_record_view(item: CappedMappingRecord) -> CappedMappingRecordView:
    return CappedMappingRecordView(
        code=item.code,
        label=item.label,
        channel=item.channel,
        active=f"{item.active}",
        model_id=item.model_id,
        source_text=item.source,
        description_text=item.description,
        checksum=item.checksum,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_mapping_record_views(items: list[CappedMappingRecord]) -> list[CappedMappingRecordView]:
    views: list[CappedMappingRecordView] = []
    for item in items:
        views.append(to_capped_mapping_record_view(item))
    return views


def sum_capped_mapping_record_view(view: CappedMappingRecordView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class CappedMappingRecordReport:
    """Totals of capped mapping records by channel."""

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


def build_capped_mapping_record_report(
    title: str,
    items: list[CappedMappingRecord],
    clock: Clock,
) -> CappedMappingRecordReport:
    groups: dict[str, list[CappedMappingRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedMappingRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CappedMappingRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_mapping_record(score: float) -> str:
    """Names the band a capped mapping record score falls in."""
    if score < 37.2:
        return "watch"
    if score < 96.6:
        return "minimal"
    return "critical"


def capped_mapping_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def capped_mapping_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_mapping_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-mapping-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
