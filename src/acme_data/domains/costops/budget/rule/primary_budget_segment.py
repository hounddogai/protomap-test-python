"""Primary budget segments: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryBudgetSegmentStatus(StrEnum):
    """Where a primary budget segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryBudgetSegment:
    """The record of a primary budget segment and its current status."""

    code: str
    label: str
    attributes: dict[str, str]
    model_id: str
    created_at: int
    duration_minutes: int
    status: PrimaryBudgetSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBudgetSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryBudgetSegmentStatus) -> bool:
        match self.status:
            case PrimaryBudgetSegmentStatus.IDLE:
                return next_ == PrimaryBudgetSegmentStatus.DRAINING or next_ == PrimaryBudgetSegmentStatus.STOPPED
            case PrimaryBudgetSegmentStatus.WARMING:
                return next_ == PrimaryBudgetSegmentStatus.READY
            case PrimaryBudgetSegmentStatus.READY:
                match next_:
                    case PrimaryBudgetSegmentStatus.DRAINING | PrimaryBudgetSegmentStatus.STOPPED:
                        return True
                return False
            case PrimaryBudgetSegmentStatus.DRAINING:
                match next_:
                    case PrimaryBudgetSegmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryBudgetSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary budget segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.duration_minutes) + float(self.created_at), 2)

    def copy(self) -> PrimaryBudgetSegment:
        return PrimaryBudgetSegment(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            model_id=self.model_id,
            created_at=self.created_at,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_budget_segment(code: str, label: str) -> PrimaryBudgetSegment:
    """Starts a primary budget segment in status idle."""
    return PrimaryBudgetSegment(
        code=code,
        label=label,
        attributes={},
        model_id="",
        created_at=0,
        duration_minutes=0,
        status=PrimaryBudgetSegmentStatus.IDLE,
    )


class PrimaryBudgetSegmentRule(Protocol):
    """A rule a primary budget segment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBudgetSegment) -> list[str]: ...


@dataclass
class PrimaryBudgetSegmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryBudgetSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBudgetSegmentCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryBudgetSegment) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryBudgetSegmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryBudgetSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class PrimaryBudgetSegmentRequiredModelIdRule:
    message: str

    def check(self, item: PrimaryBudgetSegment) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBudgetSegmentModelIdLengthRule:
    max_length: int

    def check(self, item: PrimaryBudgetSegment) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBudgetSegmentValidator:
    """Runs every rule of a primary budget segment."""

    rules: list[PrimaryBudgetSegmentRule]

    def validate(self, item: PrimaryBudgetSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryBudgetSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBudgetSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_budget_segment_validator() -> PrimaryBudgetSegmentValidator:
    return PrimaryBudgetSegmentValidator(
        rules=[PrimaryBudgetSegmentRequiredCodeRule(message="primary budget segment needs this field"), PrimaryBudgetSegmentCreatedAtRangeRule(min=64, max=3600), PrimaryBudgetSegmentAllowedLabelRule(allowed=["adaptive"]), PrimaryBudgetSegmentRequiredModelIdRule(message="primary budget segment needs a value"), PrimaryBudgetSegmentModelIdLengthRule(max_length=255)],
    )


@dataclass
class PrimaryBudgetSegmentReport:
    """Totals of primary budget segments by label."""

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


def build_primary_budget_segment_report(
    title: str,
    items: list[PrimaryBudgetSegment],
    clock: Clock,
) -> PrimaryBudgetSegmentReport:
    groups: dict[str, list[PrimaryBudgetSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryBudgetSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return PrimaryBudgetSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_budget_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_primary_budget_segment_code(code: str) -> str:
    """Puts a primary budget segment code in its canonical PBS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PBS-"):
        return clean
    return f"PBS-{clean.replace(' ', '-')}"


def merge_primary_budget_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
