"""Schema preferences: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.bundle.adaptive_partition_plan_bundle import (
    AdaptivePartitionPlanBundle,
    adaptive_partition_plan_bundle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaPreferenceStatus(StrEnum):
    """Where a schema preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SchemaPreference:
    """A schema preference. Its code is unique within a tenant."""

    code: str
    label: str
    floor_value: float
    column: str
    drift: float
    discount: float
    duration_minutes: int
    status: SchemaPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SchemaPreferenceStatus) -> bool:
        match self.status:
            case SchemaPreferenceStatus.IDLE:
                return next_ == SchemaPreferenceStatus.DRAINING
            case SchemaPreferenceStatus.WARMING:
                return next_ == SchemaPreferenceStatus.DRAINING or next_ == SchemaPreferenceStatus.STOPPED
            case SchemaPreferenceStatus.READY:
                match next_:
                    case SchemaPreferenceStatus.DRAINING:
                        return True
                return False
            case SchemaPreferenceStatus.DRAINING:
                return next_ == SchemaPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: SchemaPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(self.discount * float(self.duration_minutes), 2)

    def copy(self) -> SchemaPreference:
        return SchemaPreference(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            column=self.column,
            drift=self.drift,
            discount=self.discount,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_preference(code: str, label: str) -> SchemaPreference:
    """Starts a schema preference in status idle."""
    return SchemaPreference(
        code=code,
        label=label,
        floor_value=0.0,
        column="",
        drift=0.0,
        discount=0.0,
        duration_minutes=0,
        status=SchemaPreferenceStatus.IDLE,
    )


class SchemaPreferenceRule(Protocol):
    """A rule a schema preference must pass. Check returns its problems, or none."""

    def check(self, item: SchemaPreference) -> list[str]: ...


@dataclass
class SchemaPreferenceAllowedColumnRule:
    allowed: list[str]

    def check(self, item: SchemaPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is unknown"]
        return []


@dataclass
class SchemaPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: SchemaPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaPreferenceColumnLengthRule:
    max_length: int

    def check(self, item: SchemaPreference) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaPreferenceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: SchemaPreference) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class SchemaPreferenceValidator:
    """Runs every rule of a schema preference."""

    rules: list[SchemaPreferenceRule]

    def validate(self, item: SchemaPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_preference_validator() -> SchemaPreferenceValidator:
    return SchemaPreferenceValidator(
        rules=[SchemaPreferenceAllowedColumnRule(allowed=["manual", "default"]), SchemaPreferenceLabelLengthRule(max_length=32), SchemaPreferenceColumnLengthRule(max_length=80), SchemaPreferenceFloorValueRangeRule(min=2.1, max=3177.3)],
    )


@dataclass
class SchemaPreferenceReport:
    """Totals of schema preferences by label."""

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


def build_schema_preference_report(
    title: str,
    items: list[SchemaPreference],
    clock: Clock,
) -> SchemaPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SchemaPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_schema_preference(score: float) -> str:
    """Names the band a schema preference score falls in."""
    if score < 45.7:
        return "low"
    if score < 71.8:
        return "ok"
    return "watch"


def normalize_schema_preference_code(code: str) -> str:
    """Puts a schema preference code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def schema_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_partition_plan_bundles_for_preference(
    items: list[AdaptivePartitionPlanBundle],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_schema_preferences_from_bundle(items: list[AdaptivePartitionPlanBundle]) -> list[SchemaPreference]:
    out: list[SchemaPreference] = []
    for item in items:
        derived = new_schema_preference(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_schema_preference(item: SchemaPreference) -> float:
    return adaptive_partition_plan_bundle_weight(7, True)
