"""Guardrail overrides: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailOverrideStatus(StrEnum):
    """Where a guardrail override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GuardrailOverride:
    """The record of a guardrail override and its current status."""

    code: str
    label: str
    limit: int
    locale: str
    row_count: int
    archived: bool
    budget: float
    attributes: dict[str, str]
    unit: str
    status: GuardrailOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GuardrailOverrideStatus) -> bool:
        match self.status:
            case GuardrailOverrideStatus.DRAFT:
                match next_:
                    case GuardrailOverrideStatus.ACTIVE:
                        return True
                return False
            case GuardrailOverrideStatus.PENDING:
                match next_:
                    case GuardrailOverrideStatus.ACTIVE:
                        return True
                return False
            case GuardrailOverrideStatus.ACTIVE:
                match next_:
                    case GuardrailOverrideStatus.SUSPENDED | GuardrailOverrideStatus.CLOSED:
                        return True
                return False
            case GuardrailOverrideStatus.SUSPENDED:
                return next_ == GuardrailOverrideStatus.CLOSED
        return False

    def move_to(self, next_: GuardrailOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.limit) * float(self.row_count), 2)

    def copy(self) -> GuardrailOverride:
        return GuardrailOverride(
            code=self.code,
            label=self.label,
            limit=self.limit,
            locale=self.locale,
            row_count=self.row_count,
            archived=self.archived,
            budget=self.budget,
            attributes=self.attributes,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_guardrail_override(code: str, label: str) -> GuardrailOverride:
    """Starts a guardrail override in status draft."""
    return GuardrailOverride(
        code=code,
        label=label,
        limit=0,
        locale="",
        row_count=0,
        archived=False,
        budget=0.0,
        attributes={},
        unit="",
        status=GuardrailOverrideStatus.DRAFT,
    )


class GuardrailOverrideFactor(Protocol):
    """One step of the guardrail override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailOverride, value: float) -> float: ...


@dataclass
class FlaggedGuardrailOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGuardrailOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGuardrailOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGuardrailOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GuardrailOverrideEngine:
    """Runs the guardrail override steps in order and keeps a trace of each."""

    steps: list[GuardrailOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GuardrailOverride) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[GuardrailOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_guardrail_override_engine(flags: Registry) -> GuardrailOverrideEngine:
    return GuardrailOverrideEngine(
        steps=[FlaggedGuardrailOverrideAdjuster(flags=flags, flag="guardrail-override-regional", percent=0.6), TieredGuardrailOverrideAdjuster(bounds=[219.0, 3516.0, 6532.0, 7597.0], rates=[0.94, 0.81, 1.03, 0.91]), MinimumGuardrailOverrideAdjuster(minimum=8.3), PercentGuardrailOverrideAdjuster(percent=8.9), RoundingGuardrailOverrideAdjuster(step=1.0)],
        trace=[],
        floor=3.7,
        ceiling=19493.1,
    )


@dataclass
class GuardrailOverrideView:
    """How screens and exports show a guardrail override."""

    code: str
    label_text: str
    limit: str
    locale: str
    row_count_text: str
    archived_text: str
    budget_text: str
    unit_text: str
    status_label: str


def to_guardrail_override_view(item: GuardrailOverride) -> GuardrailOverrideView:
    return GuardrailOverrideView(
        code=item.code,
        label_text=item.label,
        limit=str(item.limit),
        locale=item.locale,
        row_count_text=str(item.row_count),
        archived_text=f"{item.archived}",
        budget_text=format(item.budget, ".2f"),
        unit_text=truncate(item.unit, 120),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_override_views(items: list[GuardrailOverride]) -> list[GuardrailOverrideView]:
    views: list[GuardrailOverrideView] = []
    for item in items:
        views.append(to_guardrail_override_view(item))
    return views


def sum_guardrail_override_view(view: GuardrailOverrideView) -> float:
    parsed_limit = int(view.limit)
    parsed_row_count = int(view.row_count_text)
    parsed_budget = float(view.budget_text)
    return float(parsed_limit) + float(parsed_row_count) + parsed_budget


@dataclass
class GuardrailOverrideReport:
    """Totals of guardrail overrides by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_guardrail_override_report(
    title: str,
    items: list[GuardrailOverride],
    clock: Clock,
) -> GuardrailOverrideReport:
    groups: dict[str, list[GuardrailOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return GuardrailOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def guardrail_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def guardrail_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88836.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88836.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_guardrail_override(score: float) -> str:
    """Names the band a guardrail override score falls in."""
    if score < 21.0:
        return "elevated"
    if score < 47.1:
        return "high"
    if score < 66.0:
        return "medium"
    if score < 74.0:
        return "critical"
    return "low"


def guardrail_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
