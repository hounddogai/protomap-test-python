"""Primary measure cycles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryMeasureCycleStatus(StrEnum):
    """Where a primary measure cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryMeasureCycle:
    """A primary measure cycle as the measure team keeps it."""

    code: str
    title: str
    retries: int
    watermark: int
    country: str
    version: int
    status: PrimaryMeasureCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMeasureCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMeasureCycleStatus) -> bool:
        match self.status:
            case PrimaryMeasureCycleStatus.IDLE:
                match next_:
                    case PrimaryMeasureCycleStatus.DRAINING | PrimaryMeasureCycleStatus.STOPPED:
                        return True
                return False
            case PrimaryMeasureCycleStatus.WARMING:
                match next_:
                    case PrimaryMeasureCycleStatus.DRAINING:
                        return True
                return False
            case PrimaryMeasureCycleStatus.READY:
                match next_:
                    case PrimaryMeasureCycleStatus.DRAINING:
                        return True
                return False
            case PrimaryMeasureCycleStatus.DRAINING:
                return next_ == PrimaryMeasureCycleStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryMeasureCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary measure cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'primary measure cycle'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.watermark) * float(self.version), 2)

    def copy(self) -> PrimaryMeasureCycle:
        return PrimaryMeasureCycle(
            code=self.code,
            title=self.title,
            retries=self.retries,
            watermark=self.watermark,
            country=self.country,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_measure_cycle(code: str, title: str) -> PrimaryMeasureCycle:
    """Starts a primary measure cycle in status idle."""
    return PrimaryMeasureCycle(
        code=code,
        title=title,
        retries=0,
        watermark=0,
        country="",
        version=0,
        status=PrimaryMeasureCycleStatus.IDLE,
    )


class PrimaryMeasureCycleRule(Protocol):
    """A rule a primary measure cycle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryMeasureCycle) -> list[str]: ...


@dataclass
class PrimaryMeasureCycleRequiredTitleRule:
    message: str

    def check(self, item: PrimaryMeasureCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMeasureCycleCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryMeasureCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryMeasureCycleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryMeasureCycle) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMeasureCycleRequiredCodeRule:
    message: str

    def check(self, item: PrimaryMeasureCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMeasureCycleValidator:
    """Runs every rule of a primary measure cycle."""

    rules: list[PrimaryMeasureCycleRule]

    def validate(self, item: PrimaryMeasureCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryMeasureCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryMeasureCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_measure_cycle_validator() -> PrimaryMeasureCycleValidator:
    return PrimaryMeasureCycleValidator(
        rules=[PrimaryMeasureCycleRequiredTitleRule(message="primary measure cycle needs an entry"), PrimaryMeasureCycleCodeLengthRule(max_length=86400), PrimaryMeasureCycleWatermarkRangeRule(min=80, max=255), PrimaryMeasureCycleRequiredCodeRule(message="primary measure cycle needs this field")],
    )


class PrimaryMeasureCycleStep(Protocol):
    """One step of the primary measure cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMeasureCycle, value: float) -> float: ...


@dataclass
class MinimumPrimaryMeasureCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryMeasureCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPrimaryMeasureCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryMeasureCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryMeasureCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryMeasureCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryMeasureCycleEngine:
    """Runs the primary measure cycle steps in order and keeps a trace of each."""

    steps: list[PrimaryMeasureCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryMeasureCycle) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[PrimaryMeasureCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_measure_cycle_engine(flags: Registry) -> PrimaryMeasureCycleEngine:
    return PrimaryMeasureCycleEngine(
        steps=[MinimumPrimaryMeasureCycleAdjuster(minimum=38.9), FlaggedPrimaryMeasureCycleAdjuster(flags=flags, flag="primary-measure-cycle-weighted", percent=8.0), RoundingPrimaryMeasureCycleAdjuster(step=0.5)],
        trace=[],
        floor=0.6,
        ceiling=96124.0,
    )


@dataclass
class PrimaryMeasureCycleView:
    """How screens and exports show a primary measure cycle."""

    code_text: str
    title_text: str
    retries: str
    watermark: str
    country: str
    version: str
    status_label: str


def to_primary_measure_cycle_view(item: PrimaryMeasureCycle) -> PrimaryMeasureCycleView:
    return PrimaryMeasureCycleView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        retries=str(item.retries),
        watermark=str(item.watermark),
        country=item.country,
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_primary_measure_cycle_views(items: list[PrimaryMeasureCycle]) -> list[PrimaryMeasureCycleView]:
    views: list[PrimaryMeasureCycleView] = []
    for item in items:
        views.append(to_primary_measure_cycle_view(item))
    return views


def sum_primary_measure_cycle_view(view: PrimaryMeasureCycleView) -> float:
    parsed_retries = int(view.retries)
    parsed_watermark = int(view.watermark)
    parsed_version = int(view.version)
    return float(parsed_retries) + float(parsed_watermark) + float(parsed_version)


@dataclass
class PrimaryMeasureCycleReport:
    """Totals of primary measure cycles by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_primary_measure_cycle_report(
    title: str,
    items: list[PrimaryMeasureCycle],
    clock: Clock,
) -> PrimaryMeasureCycleReport:
    groups: dict[str, list[PrimaryMeasureCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryMeasureCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return PrimaryMeasureCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_measure_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_measure_cycle_code(code: str) -> str:
    """Puts a primary measure cycle code in its canonical PMC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMC-"):
        return clean
    return f"PMC-{clean.replace(' ', '-')}"
