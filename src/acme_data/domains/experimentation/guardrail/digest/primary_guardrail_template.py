"""Primary guardrail templates: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryGuardrailTemplateStatus(StrEnum):
    """Where a primary guardrail template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryGuardrailTemplate:
    """One primary guardrail template, with what the planners need to act on it."""

    code: str
    name: str
    floor_value: float
    version: int
    archived: bool
    starts_at: int
    sample_rate: float
    status: PrimaryGuardrailTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryGuardrailTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryGuardrailTemplateStatus) -> bool:
        match self.status:
            case PrimaryGuardrailTemplateStatus.NEW:
                return next_ == PrimaryGuardrailTemplateStatus.DONE
            case PrimaryGuardrailTemplateStatus.QUEUED:
                match next_:
                    case PrimaryGuardrailTemplateStatus.RUNNING | PrimaryGuardrailTemplateStatus.DONE:
                        return True
                return False
            case PrimaryGuardrailTemplateStatus.RUNNING:
                match next_:
                    case PrimaryGuardrailTemplateStatus.DONE:
                        return True
                return False
            case PrimaryGuardrailTemplateStatus.DONE:
                return next_ == PrimaryGuardrailTemplateStatus.FAILED
        return False

    def move_to(self, next_: PrimaryGuardrailTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary guardrail template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'primary guardrail template'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.floor_value + float(self.version), 2)

    def copy(self) -> PrimaryGuardrailTemplate:
        return PrimaryGuardrailTemplate(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            version=self.version,
            archived=self.archived,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_guardrail_template(code: str, name: str) -> PrimaryGuardrailTemplate:
    """Starts a primary guardrail template in status new."""
    return PrimaryGuardrailTemplate(
        code=code,
        name=name,
        floor_value=0.0,
        version=0,
        archived=False,
        starts_at=0,
        sample_rate=0.0,
        status=PrimaryGuardrailTemplateStatus.NEW,
    )


class PrimaryGuardrailTemplateRule(Protocol):
    """A rule a primary guardrail template must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryGuardrailTemplate) -> list[str]: ...


@dataclass
class PrimaryGuardrailTemplateCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryGuardrailTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryGuardrailTemplateArchivedGuardRule:
    limit: float

    def check(self, item: PrimaryGuardrailTemplate) -> list[str]:
        if item.archived and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while archived"]
        return []


@dataclass
class PrimaryGuardrailTemplateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryGuardrailTemplate) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class PrimaryGuardrailTemplateRequiredCodeRule:
    message: str

    def check(self, item: PrimaryGuardrailTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGuardrailTemplateNameLengthRule:
    max_length: int

    def check(self, item: PrimaryGuardrailTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryGuardrailTemplateValidator:
    """Runs every rule of a primary guardrail template."""

    rules: list[PrimaryGuardrailTemplateRule]

    def validate(self, item: PrimaryGuardrailTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryGuardrailTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryGuardrailTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_guardrail_template_validator() -> PrimaryGuardrailTemplateValidator:
    return PrimaryGuardrailTemplateValidator(
        rules=[PrimaryGuardrailTemplateCodeLengthRule(max_length=80), PrimaryGuardrailTemplateArchivedGuardRule(limit=5.5), PrimaryGuardrailTemplateFloorValueRangeRule(min=3.9, max=3329.7), PrimaryGuardrailTemplateRequiredCodeRule(message="primary guardrail template needs this field"), PrimaryGuardrailTemplateNameLengthRule(max_length=1000)],
    )


class PrimaryGuardrailTemplateAdjuster(Protocol):
    """One step of the primary guardrail template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryGuardrailTemplate, value: float) -> float: ...


@dataclass
class TieredPrimaryGuardrailTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryGuardrailTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NamePrimaryGuardrailTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryGuardrailTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryGuardrailTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryGuardrailTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryGuardrailTemplateFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: PrimaryGuardrailTemplate, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentPrimaryGuardrailTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryGuardrailTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryGuardrailTemplateEngine:
    """Runs the primary guardrail template steps in order and keeps a trace of each."""

    steps: list[PrimaryGuardrailTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryGuardrailTemplate) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[PrimaryGuardrailTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_guardrail_template_engine(flags: Registry) -> PrimaryGuardrailTemplateEngine:
    return PrimaryGuardrailTemplateEngine(
        steps=[TieredPrimaryGuardrailTemplateAdjuster(bounds=[437.0, 1565.0, 7293.0, 7912.0], rates=[1.01, 1.12, 0.95, 0.88]), NamePrimaryGuardrailTemplateAdjuster(factors={"west": 0.8, "east": 1.35, "retail": 1.33}), FlaggedPrimaryGuardrailTemplateAdjuster(flags=flags, flag="primary-guardrail-template-weighted", percent=-2.4), PrimaryGuardrailTemplateFloorValueOffsetAdjuster(weight=0.17), PercentPrimaryGuardrailTemplateAdjuster(percent=17.2)],
        trace=[],
        floor=1.0,
        ceiling=96590.1,
    )


@dataclass
class PrimaryGuardrailTemplateReport:
    """Totals of primary guardrail templates by name."""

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


def build_primary_guardrail_template_report(
    title: str,
    items: list[PrimaryGuardrailTemplate],
    clock: Clock,
) -> PrimaryGuardrailTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryGuardrailTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_guardrail_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_guardrail_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_primary_guardrail_template(score: float) -> str:
    """Names the band a primary guardrail template score falls in."""
    if score < 5.1:
        return "watch"
    if score < 5.5:
        return "high"
    if score < 36.1:
        return "minimal"
    if score < 97.0:
        return "medium"
    return "low"


def primary_guardrail_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
