"""Strict guardrail summaries: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictGuardrailSummaryStatus(StrEnum):
    """Where a strict guardrail summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictGuardrailSummary:
    """The record of a strict guardrail summary and its current status."""

    code: str
    label: str
    quantity: int
    watermark: int
    active: bool
    status: StrictGuardrailSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGuardrailSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictGuardrailSummaryStatus) -> bool:
        match self.status:
            case StrictGuardrailSummaryStatus.PLANNED:
                return next_ == StrictGuardrailSummaryStatus.SCHEDULED or next_ == StrictGuardrailSummaryStatus.COMPLETED
            case StrictGuardrailSummaryStatus.SCHEDULED:
                return next_ == StrictGuardrailSummaryStatus.IN_PROGRESS
            case StrictGuardrailSummaryStatus.IN_PROGRESS:
                return next_ == StrictGuardrailSummaryStatus.COMPLETED or next_ == StrictGuardrailSummaryStatus.CANCELLED
            case StrictGuardrailSummaryStatus.COMPLETED:
                match next_:
                    case StrictGuardrailSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictGuardrailSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict guardrail summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_value(self) -> float:
        return round(float(self.quantity) - float(self.watermark), 2)

    def copy(self) -> StrictGuardrailSummary:
        return StrictGuardrailSummary(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            watermark=self.watermark,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_guardrail_summary(code: str, label: str) -> StrictGuardrailSummary:
    """Starts a strict guardrail summary in status planned."""
    return StrictGuardrailSummary(
        code=code,
        label=label,
        quantity=0,
        watermark=0,
        active=False,
        status=StrictGuardrailSummaryStatus.PLANNED,
    )


class StrictGuardrailSummaryRule(Protocol):
    """A rule a strict guardrail summary must pass. Check returns its problems, or none."""

    def check(self, item: StrictGuardrailSummary) -> list[str]: ...


@dataclass
class StrictGuardrailSummaryAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StrictGuardrailSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class StrictGuardrailSummaryActiveGuardRule:
    limit: int

    def check(self, item: StrictGuardrailSummary) -> list[str]:
        if item.active and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while active"]
        return []


@dataclass
class StrictGuardrailSummaryCodeLengthRule:
    max_length: int

    def check(self, item: StrictGuardrailSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGuardrailSummaryWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StrictGuardrailSummary) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class StrictGuardrailSummaryLabelLengthRule:
    max_length: int

    def check(self, item: StrictGuardrailSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGuardrailSummaryValidator:
    """Runs every rule of a strict guardrail summary."""

    rules: list[StrictGuardrailSummaryRule]

    def validate(self, item: StrictGuardrailSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictGuardrailSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictGuardrailSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_guardrail_summary_validator() -> StrictGuardrailSummaryValidator:
    return StrictGuardrailSummaryValidator(
        rules=[StrictGuardrailSummaryAllowedLabelRule(allowed=[]), StrictGuardrailSummaryActiveGuardRule(limit=32), StrictGuardrailSummaryCodeLengthRule(max_length=32), StrictGuardrailSummaryWatermarkRangeRule(min=86400, max=86400), StrictGuardrailSummaryLabelLengthRule(max_length=64)],
    )


class StrictGuardrailSummaryStep(Protocol):
    """One step of the strict guardrail summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictGuardrailSummary, value: float) -> float: ...


@dataclass
class FlaggedStrictGuardrailSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictGuardrailSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStrictGuardrailSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictGuardrailSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictGuardrailSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictGuardrailSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictGuardrailSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictGuardrailSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelStrictGuardrailSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictGuardrailSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictGuardrailSummaryEngine:
    """Runs the strict guardrail summary steps in order and keeps a trace of each."""

    steps: list[StrictGuardrailSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictGuardrailSummary) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[StrictGuardrailSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_guardrail_summary_engine(flags: Registry) -> StrictGuardrailSummaryEngine:
    return StrictGuardrailSummaryEngine(
        steps=[FlaggedStrictGuardrailSummaryAdjuster(flags=flags, flag="strict-guardrail-summary-weighted", percent=9.8), PercentStrictGuardrailSummaryAdjuster(percent=5.6), CapStrictGuardrailSummaryAdjuster(cap=26767.0), MinimumStrictGuardrailSummaryAdjuster(minimum=44.6), LabelStrictGuardrailSummaryAdjuster(factors={"central": 0.85})],
        trace=[],
        floor=3.0,
        ceiling=95199.8,
    )


@dataclass
class StrictGuardrailSummaryView:
    """How screens and exports show a strict guardrail summary."""

    code: str
    label_text: str
    quantity: str
    watermark_text: str
    active: str
    status_label: str


def to_strict_guardrail_summary_view(item: StrictGuardrailSummary) -> StrictGuardrailSummaryView:
    return StrictGuardrailSummaryView(
        code=truncate(item.code, 80),
        label_text=item.label,
        quantity=str(item.quantity),
        watermark_text=str(item.watermark),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_guardrail_summary_views(items: list[StrictGuardrailSummary]) -> list[StrictGuardrailSummaryView]:
    views: list[StrictGuardrailSummaryView] = []
    for item in items:
        views.append(to_strict_guardrail_summary_view(item))
    return views


def sum_strict_guardrail_summary_view(view: StrictGuardrailSummaryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_quantity) + float(parsed_watermark)


@dataclass
class StrictGuardrailSummaryReport:
    """Totals of strict guardrail summaries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_strict_guardrail_summary_report(
    title: str,
    items: list[StrictGuardrailSummary],
    clock: Clock,
) -> StrictGuardrailSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictGuardrailSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_guardrail_summary_code(code: str) -> str:
    """Puts a strict guardrail summary code in its canonical SGS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SGS-"):
        return clean
    return f"SGS-{clean.replace(' ', '-')}"


def strict_guardrail_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51886.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51886.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_guardrail_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-guardrail-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
