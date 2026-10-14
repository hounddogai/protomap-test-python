"""Legacy experiment overrides: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyExperimentOverrideStatus(StrEnum):
    """Where a legacy experiment override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyExperimentOverride:
    """The record of a legacy experiment override and its current status."""

    code: str
    title: str
    contact_email: str
    tags: list[str]
    unit: str
    active: bool
    quantity: int
    status: LegacyExperimentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExperimentOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyExperimentOverrideStatus) -> bool:
        match self.status:
            case LegacyExperimentOverrideStatus.NEW:
                match next_:
                    case LegacyExperimentOverrideStatus.QUEUED | LegacyExperimentOverrideStatus.DONE:
                        return True
                return False
            case LegacyExperimentOverrideStatus.QUEUED:
                match next_:
                    case LegacyExperimentOverrideStatus.RUNNING | LegacyExperimentOverrideStatus.FAILED:
                        return True
                return False
            case LegacyExperimentOverrideStatus.RUNNING:
                match next_:
                    case LegacyExperimentOverrideStatus.DONE | LegacyExperimentOverrideStatus.FAILED:
                        return True
                return False
            case LegacyExperimentOverrideStatus.DONE:
                return next_ == LegacyExperimentOverrideStatus.FAILED
        return False

    def move_to(self, next_: LegacyExperimentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy experiment override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> LegacyExperimentOverride:
        return LegacyExperimentOverride(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            tags=self.tags,
            unit=self.unit,
            active=self.active,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_experiment_override(code: str, title: str) -> LegacyExperimentOverride:
    """Starts a legacy experiment override in status new."""
    return LegacyExperimentOverride(
        code=code,
        title=title,
        contact_email="",
        tags=[],
        unit="",
        active=False,
        quantity=0,
        status=LegacyExperimentOverrideStatus.NEW,
    )


class LegacyExperimentOverrideRule(Protocol):
    """A rule a legacy experiment override must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExperimentOverride) -> list[str]: ...


@dataclass
class LegacyExperimentOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyExperimentOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class LegacyExperimentOverrideRequiredTitleRule:
    message: str

    def check(self, item: LegacyExperimentOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExperimentOverrideTitleLengthRule:
    max_length: int

    def check(self, item: LegacyExperimentOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExperimentOverrideValidator:
    """Runs every rule of a legacy experiment override."""

    rules: list[LegacyExperimentOverrideRule]

    def validate(self, item: LegacyExperimentOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExperimentOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExperimentOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_experiment_override_validator() -> LegacyExperimentOverrideValidator:
    return LegacyExperimentOverrideValidator(
        rules=[LegacyExperimentOverrideAllowedCodeRule(allowed=["strict", "weighted"]), LegacyExperimentOverrideRequiredTitleRule(message="legacy experiment override needs a value"), LegacyExperimentOverrideTitleLengthRule(max_length=120)],
    )


class LegacyExperimentOverrideModifier(Protocol):
    """One step of the legacy experiment override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExperimentOverride, value: float) -> float: ...


@dataclass
class UnitLegacyExperimentOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LegacyExperimentOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyExperimentOverrideQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: LegacyExperimentOverride, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapLegacyExperimentOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyExperimentOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyExperimentOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyExperimentOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyExperimentOverrideEngine:
    """Runs the legacy experiment override steps in order and keeps a trace of each."""

    steps: list[LegacyExperimentOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyExperimentOverride) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyExperimentOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_experiment_override_engine() -> LegacyExperimentOverrideEngine:
    return LegacyExperimentOverrideEngine(
        steps=[UnitLegacyExperimentOverrideAdjuster(factors={"south": 0.72, "west": 0.81}), LegacyExperimentOverrideQuantityOffsetAdjuster(weight=1.74), CapLegacyExperimentOverrideAdjuster(cap=41335.0), RoundingLegacyExperimentOverrideAdjuster(step=0.5)],
        trace=[],
        floor=4.5,
        ceiling=38978.9,
    )


@dataclass
class LegacyExperimentOverrideView:
    """How screens and exports show a legacy experiment override."""

    code: str
    title: str
    contact_email: str
    unit_text: str
    active: str
    quantity_text: str
    status_label: str


def to_legacy_experiment_override_view(item: LegacyExperimentOverride) -> LegacyExperimentOverrideView:
    return LegacyExperimentOverrideView(
        code=item.code,
        title=item.title,
        contact_email=truncate(item.contact_email, 80),
        unit_text=item.unit,
        active=f"{item.active}",
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_experiment_override_views(
    items: list[LegacyExperimentOverride],
) -> list[LegacyExperimentOverrideView]:
    views: list[LegacyExperimentOverrideView] = []
    for item in items:
        views.append(to_legacy_experiment_override_view(item))
    return views


def sum_legacy_experiment_override_view(view: LegacyExperimentOverrideView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class LegacyExperimentOverrideReport:
    """Totals of legacy experiment overrides by unit."""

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


def build_legacy_experiment_override_report(
    title: str,
    items: list[LegacyExperimentOverride],
    clock: Clock,
) -> LegacyExperimentOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyExperimentOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_experiment_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_experiment_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
