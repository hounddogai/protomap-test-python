"""Warehouse credit mappings: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class WarehouseCreditMappingStatus(StrEnum):
    """Where a warehouse credit mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WarehouseCreditMapping:
    """One warehouse credit mapping, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    region: str
    schema_version: int
    status: WarehouseCreditMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditMappingStatus) -> bool:
        match self.status:
            case WarehouseCreditMappingStatus.IDLE:
                return next_ == WarehouseCreditMappingStatus.DRAINING
            case WarehouseCreditMappingStatus.WARMING:
                return next_ == WarehouseCreditMappingStatus.READY
            case WarehouseCreditMappingStatus.READY:
                return next_ == WarehouseCreditMappingStatus.DRAINING or next_ == WarehouseCreditMappingStatus.STOPPED
            case WarehouseCreditMappingStatus.DRAINING:
                return next_ == WarehouseCreditMappingStatus.STOPPED
        return False

    def move_to(self, next_: WarehouseCreditMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> WarehouseCreditMapping:
        return WarehouseCreditMapping(
            code=self.code,
            label=self.label,
            column=self.column,
            region=self.region,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_warehouse_credit_mapping(code: str, label: str) -> WarehouseCreditMapping:
    """Starts a warehouse credit mapping in status idle."""
    return WarehouseCreditMapping(
        code=code,
        label=label,
        column="",
        region="",
        schema_version=0,
        status=WarehouseCreditMappingStatus.IDLE,
    )


class WarehouseCreditMappingRule(Protocol):
    """A rule a warehouse credit mapping must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditMapping) -> list[str]: ...


@dataclass
class WarehouseCreditMappingCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditMappingLabelLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditMappingCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditMappingRequiredRegionRule:
    message: str

    def check(self, item: WarehouseCreditMapping) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditMappingRequiredColumnRule:
    message: str

    def check(self, item: WarehouseCreditMapping) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditMappingValidator:
    """Runs every rule of a warehouse credit mapping."""

    rules: list[WarehouseCreditMappingRule]

    def validate(self, item: WarehouseCreditMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_mapping_validator() -> WarehouseCreditMappingValidator:
    return WarehouseCreditMappingValidator(
        rules=[WarehouseCreditMappingCodePrefixRule(prefix="OPS"), WarehouseCreditMappingLabelLengthRule(max_length=80), WarehouseCreditMappingCodeLengthRule(max_length=86400), WarehouseCreditMappingRequiredRegionRule(message="warehouse credit mapping needs an entry"), WarehouseCreditMappingRequiredColumnRule(message="warehouse credit mapping needs an entry")],
    )


@dataclass
class WarehouseCreditMappingView:
    """How screens and exports show a warehouse credit mapping."""

    code_text: str
    label: str
    column: str
    region: str
    schema_version: str
    status_label: str


def to_warehouse_credit_mapping_view(item: WarehouseCreditMapping) -> WarehouseCreditMappingView:
    return WarehouseCreditMappingView(
        code_text=item.code,
        label=truncate(item.label, 40),
        column=truncate(item.column, 40),
        region=truncate(item.region, 40),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_mapping_views(items: list[WarehouseCreditMapping]) -> list[WarehouseCreditMappingView]:
    views: list[WarehouseCreditMappingView] = []
    for item in items:
        views.append(to_warehouse_credit_mapping_view(item))
    return views


def sum_warehouse_credit_mapping_view(view: WarehouseCreditMappingView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


def warehouse_credit_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def warehouse_credit_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
