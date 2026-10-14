"""Partition plan drafts: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanDraftStatus(StrEnum):
    """Where a partition plan draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PartitionPlanDraft:
    """The record of a partition plan draft and its current status."""

    code: str
    name: str
    bytes_scanned: int
    sequence: int
    minimum: float
    description: str
    watermark: int
    source: str
    attempts: int
    status: PartitionPlanDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanDraftStatus) -> bool:
        match self.status:
            case PartitionPlanDraftStatus.NEW:
                match next_:
                    case PartitionPlanDraftStatus.RUNNING | PartitionPlanDraftStatus.FAILED:
                        return True
                return False
            case PartitionPlanDraftStatus.QUEUED:
                match next_:
                    case PartitionPlanDraftStatus.RUNNING:
                        return True
                return False
            case PartitionPlanDraftStatus.RUNNING:
                return next_ == PartitionPlanDraftStatus.DONE
            case PartitionPlanDraftStatus.DONE:
                match next_:
                    case PartitionPlanDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(float(self.attempts) + float(self.watermark), 2)

    def copy(self) -> PartitionPlanDraft:
        return PartitionPlanDraft(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            sequence=self.sequence,
            minimum=self.minimum,
            description=self.description,
            watermark=self.watermark,
            source=self.source,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_partition_plan_draft(code: str, name: str) -> PartitionPlanDraft:
    """Starts a partition plan draft in status new."""
    return PartitionPlanDraft(
        code=code,
        name=name,
        bytes_scanned=0,
        sequence=0,
        minimum=0.0,
        description="",
        watermark=0,
        source="",
        attempts=0,
        status=PartitionPlanDraftStatus.NEW,
    )


class PartitionPlanDraftRule(Protocol):
    """A rule a partition plan draft must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanDraft) -> list[str]: ...


@dataclass
class PartitionPlanDraftRequiredNameRule:
    message: str

    def check(self, item: PartitionPlanDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanDraftNameLengthRule:
    max_length: int

    def check(self, item: PartitionPlanDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanDraftAllowedSourceRule:
    allowed: list[str]

    def check(self, item: PartitionPlanDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is above maximum"]
        return []


@dataclass
class PartitionPlanDraftValidator:
    """Runs every rule of a partition plan draft."""

    rules: list[PartitionPlanDraftRule]

    def validate(self, item: PartitionPlanDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_draft_validator() -> PartitionPlanDraftValidator:
    return PartitionPlanDraftValidator(
        rules=[PartitionPlanDraftRequiredNameRule(message="partition plan draft needs this field"), PartitionPlanDraftNameLengthRule(max_length=32), PartitionPlanDraftAllowedSourceRule(allowed=["primary"])],
    )


class PartitionPlanDraftAdjuster(Protocol):
    """One step of the partition plan draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanDraft, value: float) -> float: ...


@dataclass
class CapPartitionPlanDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPartitionPlanDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourcePartitionPlanDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PartitionPlanDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PartitionPlanDraftEngine:
    """Runs the partition plan draft steps in order and keeps a trace of each."""

    steps: list[PartitionPlanDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanDraft) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[PartitionPlanDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_draft_engine(flags: Registry) -> PartitionPlanDraftEngine:
    return PartitionPlanDraftEngine(
        steps=[CapPartitionPlanDraftAdjuster(cap=42212.0), FlaggedPartitionPlanDraftAdjuster(flags=flags, flag="partition-plan-draft-manual", percent=-3.9), SourcePartitionPlanDraftAdjuster(factors={"central": 1.23})],
        trace=[],
        floor=2.8,
        ceiling=23273.6,
    )


@dataclass
class PartitionPlanDraftView:
    """How screens and exports show a partition plan draft."""

    code_text: str
    name_text: str
    bytes_scanned: str
    sequence_text: str
    minimum: str
    description_text: str
    watermark: str
    source_text: str
    attempts: str
    status_label: str


def to_partition_plan_draft_view(item: PartitionPlanDraft) -> PartitionPlanDraftView:
    return PartitionPlanDraftView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        bytes_scanned=str(item.bytes_scanned),
        sequence_text=str(item.sequence),
        minimum=format(item.minimum, ".2f"),
        description_text=item.description,
        watermark=str(item.watermark),
        source_text=item.source,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_draft_views(items: list[PartitionPlanDraft]) -> list[PartitionPlanDraftView]:
    views: list[PartitionPlanDraftView] = []
    for item in items:
        views.append(to_partition_plan_draft_view(item))
    return views


def sum_partition_plan_draft_view(view: PartitionPlanDraftView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sequence = int(view.sequence_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_bytes_scanned) + float(parsed_sequence) + parsed_minimum


@dataclass
class PartitionPlanDraftReport:
    """Totals of partition plan drafts by source."""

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


def build_partition_plan_draft_report(
    title: str,
    items: list[PartitionPlanDraft],
    clock: Clock,
) -> PartitionPlanDraftReport:
    groups: dict[str, list[PartitionPlanDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PartitionPlanDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def partition_plan_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def partition_plan_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40263.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40263.0:
            break
        spent += amount
        accepted += 1
    return accepted


def partition_plan_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
