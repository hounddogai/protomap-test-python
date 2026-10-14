"""View templates: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewTemplateStatus(StrEnum):
    """Where a view template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewTemplate:
    """The record of a view template and its current status."""

    code: str
    title: str
    source: str
    floor_value: float
    attributes: dict[str, str]
    status: ViewTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewTemplateStatus) -> bool:
        match self.status:
            case ViewTemplateStatus.PROPOSED:
                match next_:
                    case ViewTemplateStatus.APPROVED:
                        return True
                return False
            case ViewTemplateStatus.APPROVED:
                match next_:
                    case ViewTemplateStatus.REJECTED:
                        return True
                return False
            case ViewTemplateStatus.REJECTED:
                match next_:
                    case ViewTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ViewTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> ViewTemplate:
        return ViewTemplate(
            code=self.code,
            title=self.title,
            source=self.source,
            floor_value=self.floor_value,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_view_template(code: str, title: str) -> ViewTemplate:
    """Starts a view template in status proposed."""
    return ViewTemplate(
        code=code,
        title=title,
        source="",
        floor_value=0.0,
        attributes={},
        status=ViewTemplateStatus.PROPOSED,
    )


class ViewTemplateAdjuster(Protocol):
    """One step of the view template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewTemplate, value: float) -> float: ...


@dataclass
class CapViewTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredViewTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumViewTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingViewTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ViewTemplateEngine:
    """Runs the view template steps in order and keeps a trace of each."""

    steps: list[ViewTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ViewTemplate) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_view_template_engine() -> ViewTemplateEngine:
    return ViewTemplateEngine(
        steps=[CapViewTemplateAdjuster(cap=19423.0), TieredViewTemplateAdjuster(bounds=[2885.0, 5843.0], rates=[1.19, 1.18]), MinimumViewTemplateAdjuster(minimum=21.5), RoundingViewTemplateAdjuster(step=0.1)],
        trace=[],
        floor=1.1,
        ceiling=63075.9,
    )


@dataclass
class ViewTemplateReport:
    """Totals of view templates by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_view_template_report(title: str, items: list[ViewTemplate], clock: Clock) -> ViewTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ViewTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_view_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_view_template_code(code: str) -> str:
    """Puts a view template code in its canonical VT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VT-"):
        return clean
    return f"VT-{clean.replace(' ', '-')}"
