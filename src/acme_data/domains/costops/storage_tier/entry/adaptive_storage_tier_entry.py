"""Adaptive storage tier entries: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.estimate.query_cost_budget import (
    QueryCostBudget,
    query_cost_budget_weight,
)
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AdaptiveStorageTierEntryStatus(StrEnum):
    """Where a adaptive storage tier entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveStorageTierEntry:
    """The record of a adaptive storage tier entry and its current status."""

    code: str
    title: str
    revision: int
    model_id: str
    attempts: int
    floor_value: float
    dataset_id: str
    capacity: int
    updated_at: int
    pinned: bool
    threshold: float
    status: AdaptiveStorageTierEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveStorageTierEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveStorageTierEntryStatus) -> bool:
        match self.status:
            case AdaptiveStorageTierEntryStatus.PROPOSED:
                match next_:
                    case AdaptiveStorageTierEntryStatus.REJECTED | AdaptiveStorageTierEntryStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveStorageTierEntryStatus.APPROVED:
                return next_ == AdaptiveStorageTierEntryStatus.REJECTED
            case AdaptiveStorageTierEntryStatus.REJECTED:
                match next_:
                    case AdaptiveStorageTierEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveStorageTierEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive storage tier entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.capacity) + self.threshold, 2)

    def copy(self) -> AdaptiveStorageTierEntry:
        return AdaptiveStorageTierEntry(
            code=self.code,
            title=self.title,
            revision=self.revision,
            model_id=self.model_id,
            attempts=self.attempts,
            floor_value=self.floor_value,
            dataset_id=self.dataset_id,
            capacity=self.capacity,
            updated_at=self.updated_at,
            pinned=self.pinned,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_storage_tier_entry(code: str, title: str) -> AdaptiveStorageTierEntry:
    """Starts a adaptive storage tier entry in status proposed."""
    return AdaptiveStorageTierEntry(
        code=code,
        title=title,
        revision=0,
        model_id="",
        attempts=0,
        floor_value=0.0,
        dataset_id="",
        capacity=0,
        updated_at=0,
        pinned=False,
        threshold=0.0,
        status=AdaptiveStorageTierEntryStatus.PROPOSED,
    )


class AdaptiveStorageTierEntryRule(Protocol):
    """A rule a adaptive storage tier entry must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveStorageTierEntry) -> list[str]: ...


@dataclass
class AdaptiveStorageTierEntryRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveStorageTierEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStorageTierEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveStorageTierEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class AdaptiveStorageTierEntryPinnedGuardRule:
    limit: int

    def check(self, item: AdaptiveStorageTierEntry) -> list[str]:
        if item.pinned and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while pinned"]
        return []


@dataclass
class AdaptiveStorageTierEntryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveStorageTierEntry) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveStorageTierEntryCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveStorageTierEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStorageTierEntryValidator:
    """Runs every rule of a adaptive storage tier entry."""

    rules: list[AdaptiveStorageTierEntryRule]

    def validate(self, item: AdaptiveStorageTierEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveStorageTierEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveStorageTierEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_storage_tier_entry_validator() -> AdaptiveStorageTierEntryValidator:
    return AdaptiveStorageTierEntryValidator(
        rules=[AdaptiveStorageTierEntryRequiredTitleRule(message="adaptive storage tier entry needs a value"), AdaptiveStorageTierEntryAllowedCodeRule(allowed=["capped", "default"]), AdaptiveStorageTierEntryPinnedGuardRule(limit=1000), AdaptiveStorageTierEntryAttemptsRangeRule(min=16, max=86400), AdaptiveStorageTierEntryCodeLengthRule(max_length=120)],
    )


class AdaptiveStorageTierEntryFactor(Protocol):
    """One step of the adaptive storage tier entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveStorageTierEntry, value: float) -> float: ...


@dataclass
class TitleAdaptiveStorageTierEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveStorageTierEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveStorageTierEntryCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: AdaptiveStorageTierEntry, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RoundingAdaptiveStorageTierEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveStorageTierEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveStorageTierEntryEngine:
    """Runs the adaptive storage tier entry steps in order and keeps a trace of each."""

    steps: list[AdaptiveStorageTierEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveStorageTierEntry) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[AdaptiveStorageTierEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_storage_tier_entry_engine() -> AdaptiveStorageTierEntryEngine:
    return AdaptiveStorageTierEntryEngine(
        steps=[TitleAdaptiveStorageTierEntryAdjuster(factors={"east": 1.37}), AdaptiveStorageTierEntryCapacityOffsetAdjuster(weight=0.41), RoundingAdaptiveStorageTierEntryAdjuster(step=1.0)],
        trace=[],
        floor=0.6,
        ceiling=77288.5,
    )


@dataclass
class AdaptiveStorageTierEntryView:
    """How screens and exports show a adaptive storage tier entry."""

    code_text: str
    title: str
    revision: str
    model_id: str
    attempts_text: str
    floor_value: str
    dataset_id_text: str
    capacity: str
    updated_at: str
    pinned: str
    threshold_text: str
    status_label: str


def to_adaptive_storage_tier_entry_view(item: AdaptiveStorageTierEntry) -> AdaptiveStorageTierEntryView:
    return AdaptiveStorageTierEntryView(
        code_text=item.code,
        title=item.title,
        revision=str(item.revision),
        model_id=item.model_id,
        attempts_text=str(item.attempts),
        floor_value=format(item.floor_value, ".2f"),
        dataset_id_text=item.dataset_id,
        capacity=str(item.capacity),
        updated_at=str(item.updated_at),
        pinned=f"{item.pinned}",
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_storage_tier_entry_views(
    items: list[AdaptiveStorageTierEntry],
) -> list[AdaptiveStorageTierEntryView]:
    views: list[AdaptiveStorageTierEntryView] = []
    for item in items:
        views.append(to_adaptive_storage_tier_entry_view(item))
    return views


def sum_adaptive_storage_tier_entry_view(view: AdaptiveStorageTierEntryView) -> float:
    parsed_revision = int(view.revision)
    parsed_attempts = int(view.attempts_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_revision) + float(parsed_attempts) + parsed_floor_value


def normalize_adaptive_storage_tier_entry_code(code: str) -> str:
    """Puts a adaptive storage tier entry code in its canonical ASTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASTE-"):
        return clean
    return f"ASTE-{clean.replace(' ', '-')}"


def adaptive_storage_tier_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_query_cost_budgets_for_entry(items: list[QueryCostBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_adaptive_storage_tier_entries_from_budget(
    items: list[QueryCostBudget],
) -> list[AdaptiveStorageTierEntry]:
    out: list[AdaptiveStorageTierEntry] = []
    for item in items:
        derived = new_adaptive_storage_tier_entry(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_adaptive_storage_tier_entry(item: AdaptiveStorageTierEntry) -> float:
    return query_cost_budget_weight(9, True)
