"""Primary steward slots: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.proposal.adaptive_glossary_term_target import (
    normalize_adaptive_glossary_term_target_code,
)
from acme_data.domains.catalogops.glossary_term.proposal.glossary_term_slot import GlossaryTermSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryStewardSlotStatus(StrEnum):
    """Where a primary steward slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryStewardSlot:
    """A primary steward slot. Its code is unique within a tenant."""

    code: str
    label: str
    unit: str
    job_id: str
    source: str
    quantity: int
    status: PrimaryStewardSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryStewardSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryStewardSlotStatus) -> bool:
        match self.status:
            case PrimaryStewardSlotStatus.NEW:
                match next_:
                    case PrimaryStewardSlotStatus.RUNNING:
                        return True
                return False
            case PrimaryStewardSlotStatus.QUEUED:
                return next_ == PrimaryStewardSlotStatus.FAILED
            case PrimaryStewardSlotStatus.RUNNING:
                match next_:
                    case PrimaryStewardSlotStatus.FAILED:
                        return True
                return False
            case PrimaryStewardSlotStatus.DONE:
                match next_:
                    case PrimaryStewardSlotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryStewardSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary steward slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> PrimaryStewardSlot:
        return PrimaryStewardSlot(
            code=self.code,
            label=self.label,
            unit=self.unit,
            job_id=self.job_id,
            source=self.source,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_steward_slot(code: str, label: str) -> PrimaryStewardSlot:
    """Starts a primary steward slot in status new."""
    return PrimaryStewardSlot(
        code=code,
        label=label,
        unit="",
        job_id="",
        source="",
        quantity=0,
        status=PrimaryStewardSlotStatus.NEW,
    )


class PrimaryStewardSlotRule(Protocol):
    """A rule a primary steward slot must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryStewardSlot) -> list[str]: ...


@dataclass
class PrimaryStewardSlotLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryStewardSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStewardSlotUnitLengthRule:
    max_length: int

    def check(self, item: PrimaryStewardSlot) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStewardSlotCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryStewardSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStewardSlotJobIdLengthRule:
    max_length: int

    def check(self, item: PrimaryStewardSlot) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStewardSlotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryStewardSlot) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class PrimaryStewardSlotValidator:
    """Runs every rule of a primary steward slot."""

    rules: list[PrimaryStewardSlotRule]

    def validate(self, item: PrimaryStewardSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryStewardSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryStewardSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_steward_slot_validator() -> PrimaryStewardSlotValidator:
    return PrimaryStewardSlotValidator(
        rules=[PrimaryStewardSlotLabelLengthRule(max_length=64), PrimaryStewardSlotUnitLengthRule(max_length=1000), PrimaryStewardSlotCodeLengthRule(max_length=1000), PrimaryStewardSlotJobIdLengthRule(max_length=3600), PrimaryStewardSlotQuantityRangeRule(min=16, max=32)],
    )


class PrimaryStewardSlotModifier(Protocol):
    """One step of the primary steward slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryStewardSlot, value: float) -> float: ...


@dataclass
class RoundingPrimaryStewardSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryStewardSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryStewardSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryStewardSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryStewardSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryStewardSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitPrimaryStewardSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PrimaryStewardSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryStewardSlotQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: PrimaryStewardSlot, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PrimaryStewardSlotEngine:
    """Runs the primary steward slot steps in order and keeps a trace of each."""

    steps: list[PrimaryStewardSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryStewardSlot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryStewardSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_steward_slot_engine() -> PrimaryStewardSlotEngine:
    return PrimaryStewardSlotEngine(
        steps=[RoundingPrimaryStewardSlotAdjuster(step=1.0), TieredPrimaryStewardSlotAdjuster(bounds=[848.0, 4823.0, 9864.0], rates=[1.0, 1.08, 1.12]), CapPrimaryStewardSlotAdjuster(cap=40923.0), UnitPrimaryStewardSlotAdjuster(factors={"east": 1.25}), PrimaryStewardSlotQuantityOffsetAdjuster(weight=0.77)],
        trace=[],
        floor=4.4,
        ceiling=68085.7,
    )


@dataclass
class PrimaryStewardSlotReport:
    """Totals of primary steward slots by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_primary_steward_slot_report(
    title: str,
    items: list[PrimaryStewardSlot],
    clock: Clock,
) -> PrimaryStewardSlotReport:
    groups: dict[str, list[PrimaryStewardSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryStewardSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryStewardSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_steward_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_steward_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_glossary_term_slots_for_slot(items: list[GlossaryTermSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_steward_slots_from_slot(items: list[GlossaryTermSlot]) -> list[PrimaryStewardSlot]:
    out: list[PrimaryStewardSlot] = []
    for item in items:
        derived = new_primary_steward_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_primary_steward_slot(item: PrimaryStewardSlot) -> str:
    return normalize_adaptive_glossary_term_target_code(item.code)
