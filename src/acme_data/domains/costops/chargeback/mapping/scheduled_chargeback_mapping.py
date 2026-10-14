"""Scheduled chargeback mappings: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledChargebackMappingStatus(StrEnum):
    """Where a scheduled chargeback mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledChargebackMapping:
    """A scheduled chargeback mapping as the chargeback team keeps it."""

    code: str
    name: str
    partition: str
    margin: float
    tags: list[str]
    checksum: str
    column: str
    ceiling: float
    status: ScheduledChargebackMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledChargebackMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledChargebackMappingStatus) -> bool:
        match self.status:
            case ScheduledChargebackMappingStatus.PROPOSED:
                return next_ == ScheduledChargebackMappingStatus.WITHDRAWN
            case ScheduledChargebackMappingStatus.APPROVED:
                return next_ == ScheduledChargebackMappingStatus.REJECTED or next_ == ScheduledChargebackMappingStatus.WITHDRAWN
            case ScheduledChargebackMappingStatus.REJECTED:
                return next_ == ScheduledChargebackMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledChargebackMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled chargeback mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled chargeback mapping'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.ceiling - self.margin, 2)

    def copy(self) -> ScheduledChargebackMapping:
        return ScheduledChargebackMapping(
            code=self.code,
            name=self.name,
            partition=self.partition,
            margin=self.margin,
            tags=self.tags,
            checksum=self.checksum,
            column=self.column,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_chargeback_mapping(code: str, name: str) -> ScheduledChargebackMapping:
    """Starts a scheduled chargeback mapping in status proposed."""
    return ScheduledChargebackMapping(
        code=code,
        name=name,
        partition="",
        margin=0.0,
        tags=[],
        checksum="",
        column="",
        ceiling=0.0,
        status=ScheduledChargebackMappingStatus.PROPOSED,
    )


class ScheduledChargebackMappingRule(Protocol):
    """A rule a scheduled chargeback mapping must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledChargebackMapping) -> list[str]: ...


@dataclass
class ScheduledChargebackMappingRequiredCodeRule:
    message: str

    def check(self, item: ScheduledChargebackMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackMappingMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledChargebackMapping) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledChargebackMappingCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledChargebackMapping) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledChargebackMappingAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledChargebackMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class ScheduledChargebackMappingRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledChargebackMapping) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackMappingNameLengthRule:
    max_length: int

    def check(self, item: ScheduledChargebackMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledChargebackMappingValidator:
    """Runs every rule of a scheduled chargeback mapping."""

    rules: list[ScheduledChargebackMappingRule]

    def validate(self, item: ScheduledChargebackMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledChargebackMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledChargebackMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_chargeback_mapping_validator() -> ScheduledChargebackMappingValidator:
    return ScheduledChargebackMappingValidator(
        rules=[ScheduledChargebackMappingRequiredCodeRule(message="scheduled chargeback mapping needs an entry"), ScheduledChargebackMappingMarginRangeRule(min=3.5, max=1471.8), ScheduledChargebackMappingCeilingRangeRule(min=6.9, max=3819.6), ScheduledChargebackMappingAllowedNameRule(allowed=["batched", "seasonal", "regional"]), ScheduledChargebackMappingRequiredChecksumRule(message="scheduled chargeback mapping needs an entry"), ScheduledChargebackMappingNameLengthRule(max_length=120)],
    )


class ScheduledChargebackMappingAdjuster(Protocol):
    """One step of the scheduled chargeback mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledChargebackMapping, value: float) -> float: ...


@dataclass
class PercentScheduledChargebackMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledChargebackMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledChargebackMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledChargebackMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledChargebackMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledChargebackMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledChargebackMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledChargebackMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledChargebackMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledChargebackMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledChargebackMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledChargebackMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledChargebackMappingEngine:
    """Runs the scheduled chargeback mapping steps in order and keeps a trace of each."""

    steps: list[ScheduledChargebackMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledChargebackMapping) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ScheduledChargebackMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_chargeback_mapping_engine(flags: Registry) -> ScheduledChargebackMappingEngine:
    return ScheduledChargebackMappingEngine(
        steps=[PercentScheduledChargebackMappingAdjuster(percent=17.7), TieredScheduledChargebackMappingAdjuster(bounds=[6219.0, 8427.0, 9242.0, 9590.0], rates=[1.09, 0.93, 1.0, 0.82]), RoundingScheduledChargebackMappingAdjuster(step=0.1), FlaggedScheduledChargebackMappingAdjuster(flags=flags, flag="scheduled-chargeback-mapping-scheduled", percent=-1.2), MinimumScheduledChargebackMappingAdjuster(minimum=6.6), CapScheduledChargebackMappingAdjuster(cap=49123.0)],
        trace=[],
        floor=1.5,
        ceiling=8264.2,
    )


@dataclass
class ScheduledChargebackMappingView:
    """How screens and exports show a scheduled chargeback mapping."""

    code_text: str
    name: str
    partition_text: str
    margin: str
    checksum: str
    column_text: str
    ceiling_text: str
    status_label: str


def to_scheduled_chargeback_mapping_view(item: ScheduledChargebackMapping) -> ScheduledChargebackMappingView:
    return ScheduledChargebackMappingView(
        code_text=item.code,
        name=item.name,
        partition_text=item.partition,
        margin=format(item.margin, ".2f"),
        checksum=truncate(item.checksum, 120),
        column_text=item.column,
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_chargeback_mapping_views(
    items: list[ScheduledChargebackMapping],
) -> list[ScheduledChargebackMappingView]:
    views: list[ScheduledChargebackMappingView] = []
    for item in items:
        views.append(to_scheduled_chargeback_mapping_view(item))
    return views


def sum_scheduled_chargeback_mapping_view(view: ScheduledChargebackMappingView) -> float:
    parsed_margin = float(view.margin)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_margin + parsed_ceiling


@dataclass
class ScheduledChargebackMappingReport:
    """Totals of scheduled chargeback mappings by name."""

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


def build_scheduled_chargeback_mapping_report(
    title: str,
    items: list[ScheduledChargebackMapping],
    clock: Clock,
) -> ScheduledChargebackMappingReport:
    groups: dict[str, list[ScheduledChargebackMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledChargebackMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ScheduledChargebackMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_scheduled_chargeback_mapping_code(code: str) -> str:
    """Puts a scheduled chargeback mapping code in its canonical SCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCM-"):
        return clean
    return f"SCM-{clean.replace(' ', '-')}"


def scheduled_chargeback_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
