"""Legacy rollback mappings: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyRollbackMappingStatus(StrEnum):
    """Where a legacy rollback mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyRollbackMapping:
    """A legacy rollback mapping as the rollback team keeps it."""

    code: str
    label: str
    row_count: int
    timezone: str
    sequence: int
    dataset_id: str
    updated_at: int
    sample_rate: float
    title: str
    created_at: int
    rate: float
    status: LegacyRollbackMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRollbackMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyRollbackMappingStatus) -> bool:
        match self.status:
            case LegacyRollbackMappingStatus.NEW:
                match next_:
                    case LegacyRollbackMappingStatus.QUEUED:
                        return True
                return False
            case LegacyRollbackMappingStatus.QUEUED:
                return next_ == LegacyRollbackMappingStatus.DONE
            case LegacyRollbackMappingStatus.RUNNING:
                return next_ == LegacyRollbackMappingStatus.DONE or next_ == LegacyRollbackMappingStatus.FAILED
            case LegacyRollbackMappingStatus.DONE:
                match next_:
                    case LegacyRollbackMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyRollbackMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy rollback mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(float(self.sequence) * self.sample_rate, 2)

    def copy(self) -> LegacyRollbackMapping:
        return LegacyRollbackMapping(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            timezone=self.timezone,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            title=self.title,
            created_at=self.created_at,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_rollback_mapping(code: str, label: str) -> LegacyRollbackMapping:
    """Starts a legacy rollback mapping in status new."""
    return LegacyRollbackMapping(
        code=code,
        label=label,
        row_count=0,
        timezone="",
        sequence=0,
        dataset_id="",
        updated_at=0,
        sample_rate=0.0,
        title="",
        created_at=0,
        rate=0.0,
        status=LegacyRollbackMappingStatus.NEW,
    )


class LegacyRollbackMappingRule(Protocol):
    """A rule a legacy rollback mapping must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRollbackMapping) -> list[str]: ...


@dataclass
class LegacyRollbackMappingUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRollbackMapping) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRollbackMappingCodeLengthRule:
    max_length: int

    def check(self, item: LegacyRollbackMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRollbackMappingAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: LegacyRollbackMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is expired"]
        return []


@dataclass
class LegacyRollbackMappingValidator:
    """Runs every rule of a legacy rollback mapping."""

    rules: list[LegacyRollbackMappingRule]

    def validate(self, item: LegacyRollbackMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyRollbackMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRollbackMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_rollback_mapping_validator() -> LegacyRollbackMappingValidator:
    return LegacyRollbackMappingValidator(
        rules=[LegacyRollbackMappingUpdatedAtRangeRule(min=64, max=80), LegacyRollbackMappingCodeLengthRule(max_length=86400), LegacyRollbackMappingAllowedDatasetIdRule(allowed=["global", "scheduled", "legacy"])],
    )


@dataclass
class LegacyRollbackMappingReport:
    """Totals of legacy rollback mappings by label."""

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


def build_legacy_rollback_mapping_report(
    title: str,
    items: list[LegacyRollbackMapping],
    clock: Clock,
) -> LegacyRollbackMappingReport:
    groups: dict[str, list[LegacyRollbackMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyRollbackMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return LegacyRollbackMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_rollback_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78123.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78123.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_rollback_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_rollback_mapping(score: float) -> str:
    """Names the band a legacy rollback mapping score falls in."""
    if score < 45.6:
        return "critical"
    if score < 56.9:
        return "ok"
    if score < 76.6:
        return "elevated"
    if score < 98.9:
        return "watch"
    return "high"
