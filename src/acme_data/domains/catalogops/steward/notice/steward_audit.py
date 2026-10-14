"""Steward audits: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_cycle.primary_domain_slot import (
    PrimaryDomainSlot,
    primary_domain_slot_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class StewardAuditStatus(StrEnum):
    """Where a steward audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardAudit:
    """The record of a steward audit and its current status."""

    code: str
    label: str
    accuracy: float
    attributes: dict[str, str]
    category: str
    visible: bool
    starts_at: int
    column: str
    duration_minutes: int
    archived: bool
    status: StewardAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardAuditStatus) -> bool:
        match self.status:
            case StewardAuditStatus.CREATED:
                return next_ == StewardAuditStatus.VALIDATED or next_ == StewardAuditStatus.PUBLISHED
            case StewardAuditStatus.VALIDATED:
                return next_ == StewardAuditStatus.PUBLISHED
            case StewardAuditStatus.PUBLISHED:
                return next_ == StewardAuditStatus.RETIRED
        return False

    def move_to(self, next_: StewardAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'steward audit'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.accuracy - float(self.starts_at), 2)

    def copy(self) -> StewardAudit:
        return StewardAudit(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            attributes=self.attributes,
            category=self.category,
            visible=self.visible,
            starts_at=self.starts_at,
            column=self.column,
            duration_minutes=self.duration_minutes,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_steward_audit(code: str, label: str) -> StewardAudit:
    """Starts a steward audit in status created."""
    return StewardAudit(
        code=code,
        label=label,
        accuracy=0.0,
        attributes={},
        category="",
        visible=False,
        starts_at=0,
        column="",
        duration_minutes=0,
        archived=False,
        status=StewardAuditStatus.CREATED,
    )


class StewardAuditRule(Protocol):
    """A rule a steward audit must pass. Check returns its problems, or none."""

    def check(self, item: StewardAudit) -> list[str]: ...


@dataclass
class StewardAuditColumnLengthRule:
    max_length: int

    def check(self, item: StewardAudit) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardAuditRequiredColumnRule:
    message: str

    def check(self, item: StewardAudit) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardAuditRequiredCodeRule:
    message: str

    def check(self, item: StewardAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardAuditVisibleGuardRule:
    limit: float

    def check(self, item: StewardAudit) -> list[str]:
        if item.visible and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while visible"]
        return []


@dataclass
class StewardAuditValidator:
    """Runs every rule of a steward audit."""

    rules: list[StewardAuditRule]

    def validate(self, item: StewardAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_audit_validator() -> StewardAuditValidator:
    return StewardAuditValidator(
        rules=[StewardAuditColumnLengthRule(max_length=255), StewardAuditRequiredColumnRule(message="steward audit needs this field"), StewardAuditRequiredCodeRule(message="steward audit needs an entry"), StewardAuditVisibleGuardRule(limit=6.2)],
    )


class StewardAuditFactor(Protocol):
    """One step of the steward audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardAudit, value: float) -> float: ...


@dataclass
class CapStewardAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryStewardAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StewardAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardAuditStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: StewardAudit, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredStewardAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StewardAuditEngine:
    """Runs the steward audit steps in order and keeps a trace of each."""

    steps: list[StewardAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardAudit) -> float:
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

    def evaluate_all(self, items: list[StewardAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_audit_engine() -> StewardAuditEngine:
    return StewardAuditEngine(
        steps=[CapStewardAuditAdjuster(cap=32074.0), CategoryStewardAuditAdjuster(factors={"east": 1.01}), StewardAuditStartsAtOffsetAdjuster(weight=1.95), TieredStewardAuditAdjuster(bounds=[3166.0, 5161.0, 8805.0, 9324.0], rates=[1.01, 0.8, 0.99, 0.97])],
        trace=[],
        floor=3.1,
        ceiling=32930.1,
    )


def merge_steward_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def steward_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def steward_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_primary_domain_slots_for_audit(items: list[PrimaryDomainSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_steward_audits_from_slot(items: list[PrimaryDomainSlot]) -> list[StewardAudit]:
    out: list[StewardAudit] = []
    for item in items:
        derived = new_steward_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_steward_audit(item: StewardAudit) -> float:
    return primary_domain_slot_weight(1, True)
