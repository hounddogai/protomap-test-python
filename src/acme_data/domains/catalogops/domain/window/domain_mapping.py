"""Domain mappings: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainMappingStatus(StrEnum):
    """Where a domain mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DomainMapping:
    """The record of a domain mapping and its current status."""

    code: str
    name: str
    priority: int
    updated_at: int
    notes: str
    freshness_hours: int
    checksum: str
    cost: float
    attributes: dict[str, str]
    archived: bool
    status: DomainMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DomainMappingStatus) -> bool:
        match self.status:
            case DomainMappingStatus.NEW:
                match next_:
                    case DomainMappingStatus.QUEUED:
                        return True
                return False
            case DomainMappingStatus.QUEUED:
                return next_ == DomainMappingStatus.FAILED
            case DomainMappingStatus.RUNNING:
                return next_ == DomainMappingStatus.DONE or next_ == DomainMappingStatus.FAILED
            case DomainMappingStatus.DONE:
                match next_:
                    case DomainMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.priority) + float(self.updated_at), 2)

    def copy(self) -> DomainMapping:
        return DomainMapping(
            code=self.code,
            name=self.name,
            priority=self.priority,
            updated_at=self.updated_at,
            notes=self.notes,
            freshness_hours=self.freshness_hours,
            checksum=self.checksum,
            cost=self.cost,
            attributes=self.attributes,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_domain_mapping(code: str, name: str) -> DomainMapping:
    """Starts a domain mapping in status new."""
    return DomainMapping(
        code=code,
        name=name,
        priority=0,
        updated_at=0,
        notes="",
        freshness_hours=0,
        checksum="",
        cost=0.0,
        attributes={},
        archived=False,
        status=DomainMappingStatus.NEW,
    )


class DomainMappingRule(Protocol):
    """A rule a domain mapping must pass. Check returns its problems, or none."""

    def check(self, item: DomainMapping) -> list[str]: ...


@dataclass
class DomainMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: DomainMapping) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainMappingFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DomainMapping) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DomainMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class DomainMappingNameLengthRule:
    max_length: int

    def check(self, item: DomainMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainMappingValidator:
    """Runs every rule of a domain mapping."""

    rules: list[DomainMappingRule]

    def validate(self, item: DomainMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_mapping_validator() -> DomainMappingValidator:
    return DomainMappingValidator(
        rules=[DomainMappingPriorityRangeRule(min=64, max=3600), DomainMappingFreshnessHoursRangeRule(min=86400, max=86400), DomainMappingAllowedCodeRule(allowed=["batched", "default"]), DomainMappingNameLengthRule(max_length=255)],
    )


class DomainMappingAdjuster(Protocol):
    """One step of the domain mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainMapping, value: float) -> float: ...


@dataclass
class PercentDomainMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDomainMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DomainMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDomainMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainMappingEngine:
    """Runs the domain mapping steps in order and keeps a trace of each."""

    steps: list[DomainMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainMapping) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[DomainMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_mapping_engine() -> DomainMappingEngine:
    return DomainMappingEngine(
        steps=[PercentDomainMappingAdjuster(percent=-4.6), NameDomainMappingAdjuster(factors={"south": 1.39}), MinimumDomainMappingAdjuster(minimum=40.6)],
        trace=[],
        floor=0.8,
        ceiling=53946.0,
    )


@dataclass
class DomainMappingReport:
    """Totals of domain mappings by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_domain_mapping_report(title: str, items: list[DomainMapping], clock: Clock) -> DomainMappingReport:
    groups: dict[str, list[DomainMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return DomainMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_domain_mapping(score: float) -> str:
    """Names the band a domain mapping score falls in."""
    if score < 22.8:
        return "watch"
    if score < 25.8:
        return "low"
    if score < 45.8:
        return "minimal"
    return "ok"


def merge_domain_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
