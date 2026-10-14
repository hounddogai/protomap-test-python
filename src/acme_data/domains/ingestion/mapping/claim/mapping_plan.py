"""Mapping plans: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.audit.global_cursor_audit import (
    GlobalCursorAudit,
    normalize_global_cursor_audit_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class MappingPlanStatus(StrEnum):
    """Where a mapping plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MappingPlan:
    """A mapping plan. Its code is unique within a tenant."""

    code: str
    title: str
    grace_days: int
    retries: int
    ends_at: int
    schema_version: int
    attributes: dict[str, str]
    owner_team: str
    status: MappingPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MappingPlanStatus) -> bool:
        match self.status:
            case MappingPlanStatus.DRAFT:
                match next_:
                    case MappingPlanStatus.PENDING:
                        return True
                return False
            case MappingPlanStatus.PENDING:
                return next_ == MappingPlanStatus.ACTIVE or next_ == MappingPlanStatus.CLOSED
            case MappingPlanStatus.ACTIVE:
                match next_:
                    case MappingPlanStatus.SUSPENDED | MappingPlanStatus.CLOSED:
                        return True
                return False
            case MappingPlanStatus.SUSPENDED:
                return next_ == MappingPlanStatus.CLOSED
        return False

    def move_to(self, next_: MappingPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.retries) - float(self.ends_at), 2)

    def copy(self) -> MappingPlan:
        return MappingPlan(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            retries=self.retries,
            ends_at=self.ends_at,
            schema_version=self.schema_version,
            attributes=self.attributes,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_mapping_plan(code: str, title: str) -> MappingPlan:
    """Starts a mapping plan in status draft."""
    return MappingPlan(
        code=code,
        title=title,
        grace_days=0,
        retries=0,
        ends_at=0,
        schema_version=0,
        attributes={},
        owner_team="",
        status=MappingPlanStatus.DRAFT,
    )


class MappingPlanRule(Protocol):
    """A rule a mapping plan must pass. Check returns its problems, or none."""

    def check(self, item: MappingPlan) -> list[str]: ...


@dataclass
class MappingPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: MappingPlan) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingPlanRequiredTitleRule:
    message: str

    def check(self, item: MappingPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingPlanSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: MappingPlan) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class MappingPlanRequiredCodeRule:
    message: str

    def check(self, item: MappingPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingPlanEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: MappingPlan) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class MappingPlanValidator:
    """Runs every rule of a mapping plan."""

    rules: list[MappingPlanRule]

    def validate(self, item: MappingPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_plan_validator() -> MappingPlanValidator:
    return MappingPlanValidator(
        rules=[MappingPlanGraceDaysRangeRule(min=120, max=120), MappingPlanRequiredTitleRule(message="mapping plan needs a value"), MappingPlanSchemaVersionRangeRule(min=255, max=86400), MappingPlanRequiredCodeRule(message="mapping plan needs a value"), MappingPlanEndsAtRangeRule(min=16, max=3600)],
    )


class MappingPlanStep(Protocol):
    """One step of the mapping plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingPlan, value: float) -> float: ...


@dataclass
class MappingPlanGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: MappingPlan, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class OwnerTeamMappingPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: MappingPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMappingPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MappingPlanEngine:
    """Runs the mapping plan steps in order and keeps a trace of each."""

    steps: list[MappingPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MappingPlan) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[MappingPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_mapping_plan_engine() -> MappingPlanEngine:
    return MappingPlanEngine(
        steps=[MappingPlanGraceDaysOffsetAdjuster(weight=0.46), OwnerTeamMappingPlanAdjuster(factors={"central": 0.99, "east": 0.96}), CapMappingPlanAdjuster(cap=46379.0)],
        trace=[],
        floor=2.5,
        ceiling=76073.1,
    )


def mapping_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_mapping_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def mapping_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_global_cursor_audits_for_plan(items: list[GlobalCursorAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_mapping_plans_from_audit(items: list[GlobalCursorAudit]) -> list[MappingPlan]:
    out: list[MappingPlan] = []
    for item in items:
        derived = new_mapping_plan(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_mapping_plan(item: MappingPlan) -> str:
    return normalize_global_cursor_audit_code(item.code)
