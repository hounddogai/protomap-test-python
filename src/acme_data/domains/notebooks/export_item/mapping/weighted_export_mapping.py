"""Weighted export mappings: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.preference.rolling_cell_run_quota import rolling_cell_run_quota_bucket
from acme_data.domains.notebooks.cell_run.preference.seasonal_cell_run_preference import SeasonalCellRunPreference
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class WeightedExportMappingStatus(StrEnum):
    """Where a weighted export mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedExportMapping:
    """A weighted export mapping. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    feature_name: str
    notes: str
    status: WeightedExportMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExportMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedExportMappingStatus) -> bool:
        match self.status:
            case WeightedExportMappingStatus.CREATED:
                match next_:
                    case WeightedExportMappingStatus.VALIDATED:
                        return True
                return False
            case WeightedExportMappingStatus.VALIDATED:
                return next_ == WeightedExportMappingStatus.PUBLISHED
            case WeightedExportMappingStatus.PUBLISHED:
                match next_:
                    case WeightedExportMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExportMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted export mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted export mapping'} {self.code}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> WeightedExportMapping:
        return WeightedExportMapping(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            feature_name=self.feature_name,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_export_mapping(code: str, name: str) -> WeightedExportMapping:
    """Starts a weighted export mapping in status created."""
    return WeightedExportMapping(
        code=code,
        name=name,
        schema_version=0,
        feature_name="",
        notes="",
        status=WeightedExportMappingStatus.CREATED,
    )


class WeightedExportMappingRule(Protocol):
    """A rule a weighted export mapping must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExportMapping) -> list[str]: ...


@dataclass
class WeightedExportMappingSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExportMapping) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class WeightedExportMappingNotesLengthRule:
    max_length: int

    def check(self, item: WeightedExportMapping) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExportMappingCodeLengthRule:
    max_length: int

    def check(self, item: WeightedExportMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExportMappingValidator:
    """Runs every rule of a weighted export mapping."""

    rules: list[WeightedExportMappingRule]

    def validate(self, item: WeightedExportMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedExportMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExportMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_export_mapping_validator() -> WeightedExportMappingValidator:
    return WeightedExportMappingValidator(
        rules=[WeightedExportMappingSchemaVersionRangeRule(min=255, max=86400), WeightedExportMappingNotesLengthRule(max_length=255), WeightedExportMappingCodeLengthRule(max_length=1000)],
    )


class WeightedExportMappingModifier(Protocol):
    """One step of the weighted export mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExportMapping, value: float) -> float: ...


@dataclass
class CapWeightedExportMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExportMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedExportMappingSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: WeightedExportMapping, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumWeightedExportMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExportMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedExportMappingEngine:
    """Runs the weighted export mapping steps in order and keeps a trace of each."""

    steps: list[WeightedExportMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedExportMapping) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WeightedExportMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_export_mapping_engine() -> WeightedExportMappingEngine:
    return WeightedExportMappingEngine(
        steps=[CapWeightedExportMappingAdjuster(cap=44880.0), WeightedExportMappingSchemaVersionOffsetAdjuster(weight=1.07), MinimumWeightedExportMappingAdjuster(minimum=49.7)],
        trace=[],
        floor=3.3,
        ceiling=38813.1,
    )


@dataclass
class WeightedExportMappingView:
    """How screens and exports show a weighted export mapping."""

    code: str
    name_text: str
    schema_version: str
    feature_name: str
    notes_text: str
    status_label: str


def to_weighted_export_mapping_view(item: WeightedExportMapping) -> WeightedExportMappingView:
    return WeightedExportMappingView(
        code=item.code,
        name_text=item.name,
        schema_version=str(item.schema_version),
        feature_name=item.feature_name,
        notes_text=truncate(item.notes, 40),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_export_mapping_views(items: list[WeightedExportMapping]) -> list[WeightedExportMappingView]:
    views: list[WeightedExportMappingView] = []
    for item in items:
        views.append(to_weighted_export_mapping_view(item))
    return views


def sum_weighted_export_mapping_view(view: WeightedExportMappingView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


def weighted_export_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_export_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_export_mapping_code(code: str) -> str:
    """Puts a weighted export mapping code in its canonical WEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WEM-"):
        return clean
    return f"WEM-{clean.replace(' ', '-')}"


def summarize_seasonal_cell_run_preferences_for_mapping(items: list[SeasonalCellRunPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_weighted_export_mappings_from_preference(
    items: list[SeasonalCellRunPreference],
) -> list[WeightedExportMapping]:
    out: list[WeightedExportMapping] = []
    for item in items:
        derived = new_weighted_export_mapping(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_weighted_export_mapping(item: WeightedExportMapping) -> str:
    return rolling_cell_run_quota_bucket(item.measured_value())
