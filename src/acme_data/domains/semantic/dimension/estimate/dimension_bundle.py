"""Dimension bundles: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class DimensionBundleStatus(StrEnum):
    """Where a dimension bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DimensionBundle:
    """A dimension bundle. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    maximum: float
    threshold: float
    notes: str
    source: str
    status: DimensionBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DimensionBundleStatus) -> bool:
        match self.status:
            case DimensionBundleStatus.PROPOSED:
                return next_ == DimensionBundleStatus.APPROVED or next_ == DimensionBundleStatus.REJECTED
            case DimensionBundleStatus.APPROVED:
                match next_:
                    case DimensionBundleStatus.REJECTED | DimensionBundleStatus.WITHDRAWN:
                        return True
                return False
            case DimensionBundleStatus.REJECTED:
                match next_:
                    case DimensionBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) - self.threshold, 2)

    def copy(self) -> DimensionBundle:
        return DimensionBundle(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            maximum=self.maximum,
            threshold=self.threshold,
            notes=self.notes,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dimension_bundle(code: str, name: str) -> DimensionBundle:
    """Starts a dimension bundle in status proposed."""
    return DimensionBundle(
        code=code,
        name=name,
        updated_at=0,
        maximum=0.0,
        threshold=0.0,
        notes="",
        source="",
        status=DimensionBundleStatus.PROPOSED,
    )


class DimensionBundleRule(Protocol):
    """A rule a dimension bundle must pass. Check returns its problems, or none."""

    def check(self, item: DimensionBundle) -> list[str]: ...


@dataclass
class DimensionBundleNotesLengthRule:
    max_length: int

    def check(self, item: DimensionBundle) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionBundleRequiredCodeRule:
    message: str

    def check(self, item: DimensionBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionBundleRequiredNameRule:
    message: str

    def check(self, item: DimensionBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionBundleNameLengthRule:
    max_length: int

    def check(self, item: DimensionBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionBundleSourceLengthRule:
    max_length: int

    def check(self, item: DimensionBundle) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionBundleValidator:
    """Runs every rule of a dimension bundle."""

    rules: list[DimensionBundleRule]

    def validate(self, item: DimensionBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_bundle_validator() -> DimensionBundleValidator:
    return DimensionBundleValidator(
        rules=[DimensionBundleNotesLengthRule(max_length=3600), DimensionBundleRequiredCodeRule(message="dimension bundle needs a value"), DimensionBundleRequiredNameRule(message="dimension bundle needs a value"), DimensionBundleNameLengthRule(max_length=64), DimensionBundleSourceLengthRule(max_length=1000)],
    )


@dataclass
class DimensionBundleView:
    """How screens and exports show a dimension bundle."""

    code: str
    name: str
    updated_at_text: str
    maximum_text: str
    threshold: str
    notes: str
    source: str
    status_label: str


def to_dimension_bundle_view(item: DimensionBundle) -> DimensionBundleView:
    return DimensionBundleView(
        code=truncate(item.code, 120),
        name=item.name,
        updated_at_text=str(item.updated_at),
        maximum_text=format(item.maximum, ".2f"),
        threshold=format(item.threshold, ".2f"),
        notes=item.notes,
        source=truncate(item.source, 40),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_bundle_views(items: list[DimensionBundle]) -> list[DimensionBundleView]:
    views: list[DimensionBundleView] = []
    for item in items:
        views.append(to_dimension_bundle_view(item))
    return views


def sum_dimension_bundle_view(view: DimensionBundleView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_maximum = float(view.maximum_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_updated_at) + parsed_maximum + parsed_threshold


def dimension_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_dimension_bundle_code(code: str) -> str:
    """Puts a dimension bundle code in its canonical DB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DB-"):
        return clean
    return f"DB-{clean.replace(' ', '-')}"


def dimension_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87447.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87447.0:
            break
        spent += amount
        accepted += 1
    return accepted
