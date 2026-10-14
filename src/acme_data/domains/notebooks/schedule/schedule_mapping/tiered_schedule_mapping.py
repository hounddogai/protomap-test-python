"""Tiered schedule mappings: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.estimate.strict_export_metric import (
    StrictExportMetric,
    strict_export_metric_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredScheduleMappingStatus(StrEnum):
    """Where a tiered schedule mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredScheduleMapping:
    """One tiered schedule mapping, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    column: str
    weight: float
    updated_at: int
    schema_version: int
    budget: float
    status: TieredScheduleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredScheduleMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredScheduleMappingStatus) -> bool:
        match self.status:
            case TieredScheduleMappingStatus.DRAFT:
                match next_:
                    case TieredScheduleMappingStatus.ACTIVE | TieredScheduleMappingStatus.SUSPENDED:
                        return True
                return False
            case TieredScheduleMappingStatus.PENDING:
                return next_ == TieredScheduleMappingStatus.ACTIVE
            case TieredScheduleMappingStatus.ACTIVE:
                return next_ == TieredScheduleMappingStatus.SUSPENDED
            case TieredScheduleMappingStatus.SUSPENDED:
                return next_ == TieredScheduleMappingStatus.CLOSED
        return False

    def move_to(self, next_: TieredScheduleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schedule mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'tiered schedule mapping'} {self.code}"

    def projected_value(self) -> float:
        return round(self.weight - float(self.updated_at), 2)

    def copy(self) -> TieredScheduleMapping:
        return TieredScheduleMapping(
            code=self.code,
            label=self.label,
            archived=self.archived,
            column=self.column,
            weight=self.weight,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_schedule_mapping(code: str, label: str) -> TieredScheduleMapping:
    """Starts a tiered schedule mapping in status draft."""
    return TieredScheduleMapping(
        code=code,
        label=label,
        archived=False,
        column="",
        weight=0.0,
        updated_at=0,
        schema_version=0,
        budget=0.0,
        status=TieredScheduleMappingStatus.DRAFT,
    )


class TieredScheduleMappingRule(Protocol):
    """A rule a tiered schedule mapping must pass. Check returns its problems, or none."""

    def check(self, item: TieredScheduleMapping) -> list[str]: ...


@dataclass
class TieredScheduleMappingRequiredCodeRule:
    message: str

    def check(self, item: TieredScheduleMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleMappingUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredScheduleMapping) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredScheduleMappingRequiredLabelRule:
    message: str

    def check(self, item: TieredScheduleMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleMappingValidator:
    """Runs every rule of a tiered schedule mapping."""

    rules: list[TieredScheduleMappingRule]

    def validate(self, item: TieredScheduleMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredScheduleMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredScheduleMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schedule_mapping_validator() -> TieredScheduleMappingValidator:
    return TieredScheduleMappingValidator(
        rules=[TieredScheduleMappingRequiredCodeRule(message="tiered schedule mapping needs an entry"), TieredScheduleMappingUpdatedAtRangeRule(min=16, max=32), TieredScheduleMappingRequiredLabelRule(message="tiered schedule mapping needs an entry")],
    )


class TieredScheduleMappingAdjuster(Protocol):
    """One step of the tiered schedule mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredScheduleMapping, value: float) -> float: ...


@dataclass
class CapTieredScheduleMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredScheduleMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredScheduleMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredScheduleMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredScheduleMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredScheduleMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduleMappingEngine:
    """Runs the tiered schedule mapping steps in order and keeps a trace of each."""

    steps: list[TieredScheduleMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredScheduleMapping) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[TieredScheduleMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_schedule_mapping_engine() -> TieredScheduleMappingEngine:
    return TieredScheduleMappingEngine(
        steps=[CapTieredScheduleMappingAdjuster(cap=4539.0), TieredTieredScheduleMappingAdjuster(bounds=[1085.0, 4608.0, 8092.0], rates=[0.85, 1.07, 1.11]), RoundingTieredScheduleMappingAdjuster(step=0.1)],
        trace=[],
        floor=2.6,
        ceiling=3692.8,
    )


def merge_tiered_schedule_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_schedule_mapping_code(code: str) -> str:
    """Puts a tiered schedule mapping code in its canonical TSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSM-"):
        return clean
    return f"TSM-{clean.replace(' ', '-')}"


def summarize_strict_export_metrics_for_mapping(items: list[StrictExportMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_tiered_schedule_mappings_from_metric(items: list[StrictExportMetric]) -> list[TieredScheduleMapping]:
    out: list[TieredScheduleMapping] = []
    for item in items:
        derived = new_tiered_schedule_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_tiered_schedule_mapping(item: TieredScheduleMapping) -> str:
    return strict_export_metric_bucket(item.projected_value())
