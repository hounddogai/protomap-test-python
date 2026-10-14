"""Dimension mappings: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class DimensionMappingStatus(StrEnum):
    """Where a dimension mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DimensionMapping:
    """The record of a dimension mapping and its current status."""

    code: str
    label: str
    job_id: str
    retries: int
    tags: list[str]
    source: str
    minimum: float
    threshold: float
    sequence: int
    grace_days: int
    status: DimensionMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DimensionMappingStatus) -> bool:
        match self.status:
            case DimensionMappingStatus.IDLE:
                match next_:
                    case DimensionMappingStatus.WARMING | DimensionMappingStatus.READY:
                        return True
                return False
            case DimensionMappingStatus.WARMING:
                return next_ == DimensionMappingStatus.READY
            case DimensionMappingStatus.READY:
                match next_:
                    case DimensionMappingStatus.DRAINING | DimensionMappingStatus.STOPPED:
                        return True
                return False
            case DimensionMappingStatus.DRAINING:
                match next_:
                    case DimensionMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'dimension mapping'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(self.minimum - float(self.retries), 2)

    def copy(self) -> DimensionMapping:
        return DimensionMapping(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            retries=self.retries,
            tags=self.tags,
            source=self.source,
            minimum=self.minimum,
            threshold=self.threshold,
            sequence=self.sequence,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dimension_mapping(code: str, label: str) -> DimensionMapping:
    """Starts a dimension mapping in status idle."""
    return DimensionMapping(
        code=code,
        label=label,
        job_id="",
        retries=0,
        tags=[],
        source="",
        minimum=0.0,
        threshold=0.0,
        sequence=0,
        grace_days=0,
        status=DimensionMappingStatus.IDLE,
    )


class DimensionMappingRule(Protocol):
    """A rule a dimension mapping must pass. Check returns its problems, or none."""

    def check(self, item: DimensionMapping) -> list[str]: ...


@dataclass
class DimensionMappingLabelLengthRule:
    max_length: int

    def check(self, item: DimensionMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionMappingRequiredLabelRule:
    message: str

    def check(self, item: DimensionMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionMappingJobIdLengthRule:
    max_length: int

    def check(self, item: DimensionMapping) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionMappingValidator:
    """Runs every rule of a dimension mapping."""

    rules: list[DimensionMappingRule]

    def validate(self, item: DimensionMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_mapping_validator() -> DimensionMappingValidator:
    return DimensionMappingValidator(
        rules=[DimensionMappingLabelLengthRule(max_length=86400), DimensionMappingRequiredLabelRule(message="dimension mapping needs this field"), DimensionMappingJobIdLengthRule(max_length=16)],
    )


def dimension_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1435.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1435.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_dimension_mapping_code(code: str) -> str:
    """Puts a dimension mapping code in its canonical DM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DM-"):
        return clean
    return f"DM-{clean.replace(' ', '-')}"
