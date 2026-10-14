"""Adaptive cursor templates: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveCursorTemplateStatus(StrEnum):
    """Where a adaptive cursor template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveCursorTemplate:
    """One adaptive cursor template, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    batch_size: int
    timezone: str
    country: str
    weight: float
    limit: int
    drift: float
    notes: str
    minimum: float
    status: AdaptiveCursorTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCursorTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCursorTemplateStatus) -> bool:
        match self.status:
            case AdaptiveCursorTemplateStatus.DRAFT:
                match next_:
                    case AdaptiveCursorTemplateStatus.ACTIVE:
                        return True
                return False
            case AdaptiveCursorTemplateStatus.PENDING:
                return next_ == AdaptiveCursorTemplateStatus.ACTIVE
            case AdaptiveCursorTemplateStatus.ACTIVE:
                match next_:
                    case AdaptiveCursorTemplateStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveCursorTemplateStatus.SUSPENDED:
                match next_:
                    case AdaptiveCursorTemplateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveCursorTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive cursor template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) + self.minimum, 2)

    def copy(self) -> AdaptiveCursorTemplate:
        return AdaptiveCursorTemplate(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            batch_size=self.batch_size,
            timezone=self.timezone,
            country=self.country,
            weight=self.weight,
            limit=self.limit,
            drift=self.drift,
            notes=self.notes,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_cursor_template(code: str, label: str) -> AdaptiveCursorTemplate:
    """Starts a adaptive cursor template in status draft."""
    return AdaptiveCursorTemplate(
        code=code,
        label=label,
        reviewer="",
        batch_size=0,
        timezone="",
        country="",
        weight=0.0,
        limit=0,
        drift=0.0,
        notes="",
        minimum=0.0,
        status=AdaptiveCursorTemplateStatus.DRAFT,
    )


class AdaptiveCursorTemplateRule(Protocol):
    """A rule a adaptive cursor template must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCursorTemplate) -> list[str]: ...


@dataclass
class AdaptiveCursorTemplateRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveCursorTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCursorTemplateDriftRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveCursorTemplate) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCursorTemplateCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveCursorTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveCursorTemplateTimezoneLengthRule:
    max_length: int

    def check(self, item: AdaptiveCursorTemplate) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCursorTemplateLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveCursorTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCursorTemplateValidator:
    """Runs every rule of a adaptive cursor template."""

    rules: list[AdaptiveCursorTemplateRule]

    def validate(self, item: AdaptiveCursorTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveCursorTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCursorTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_cursor_template_validator() -> AdaptiveCursorTemplateValidator:
    return AdaptiveCursorTemplateValidator(
        rules=[AdaptiveCursorTemplateRequiredLabelRule(message="adaptive cursor template needs an entry"), AdaptiveCursorTemplateDriftRangeRule(min=6.3, max=1321.8), AdaptiveCursorTemplateCodePrefixRule(prefix="REF"), AdaptiveCursorTemplateTimezoneLengthRule(max_length=86400), AdaptiveCursorTemplateLabelLengthRule(max_length=16)],
    )


class AdaptiveCursorTemplateStep(Protocol):
    """One step of the adaptive cursor template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCursorTemplate, value: float) -> float: ...


@dataclass
class MinimumAdaptiveCursorTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveCursorTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveCursorTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveCursorTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveCursorTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveCursorTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveCursorTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveCursorTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveCursorTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveCursorTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveCursorTemplateEngine:
    """Runs the adaptive cursor template steps in order and keeps a trace of each."""

    steps: list[AdaptiveCursorTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveCursorTemplate) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCursorTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_cursor_template_engine() -> AdaptiveCursorTemplateEngine:
    return AdaptiveCursorTemplateEngine(
        steps=[MinimumAdaptiveCursorTemplateAdjuster(minimum=11.4), PercentAdaptiveCursorTemplateAdjuster(percent=0.7), CapAdaptiveCursorTemplateAdjuster(cap=48999.0), TieredAdaptiveCursorTemplateAdjuster(bounds=[3576.0, 6547.0], rates=[1.18, 1.16]), RoundingAdaptiveCursorTemplateAdjuster(step=0.25)],
        trace=[],
        floor=3.7,
        ceiling=57832.2,
    )


@dataclass
class AdaptiveCursorTemplateView:
    """How screens and exports show a adaptive cursor template."""

    code: str
    label_text: str
    reviewer: str
    batch_size: str
    timezone: str
    country_text: str
    weight: str
    limit: str
    drift: str
    notes_text: str
    minimum_text: str
    status_label: str


def to_adaptive_cursor_template_view(item: AdaptiveCursorTemplate) -> AdaptiveCursorTemplateView:
    return AdaptiveCursorTemplateView(
        code=truncate(item.code, 120),
        label_text=truncate(item.label, 64),
        reviewer=item.reviewer,
        batch_size=str(item.batch_size),
        timezone=truncate(item.timezone, 80),
        country_text=truncate(item.country, 80),
        weight=format(item.weight, ".2f"),
        limit=str(item.limit),
        drift=format(item.drift, ".2f"),
        notes_text=item.notes,
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_cursor_template_views(items: list[AdaptiveCursorTemplate]) -> list[AdaptiveCursorTemplateView]:
    views: list[AdaptiveCursorTemplateView] = []
    for item in items:
        views.append(to_adaptive_cursor_template_view(item))
    return views


def sum_adaptive_cursor_template_view(view: AdaptiveCursorTemplateView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_weight = float(view.weight)
    parsed_limit = int(view.limit)
    return float(parsed_batch_size) + parsed_weight + float(parsed_limit)


@dataclass
class AdaptiveCursorTemplateReport:
    """Totals of adaptive cursor templates by country."""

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


def build_adaptive_cursor_template_report(
    title: str,
    items: list[AdaptiveCursorTemplate],
    clock: Clock,
) -> AdaptiveCursorTemplateReport:
    groups: dict[str, list[AdaptiveCursorTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveCursorTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return AdaptiveCursorTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_adaptive_cursor_template(score: float) -> str:
    """Names the band a adaptive cursor template score falls in."""
    if score < 17.4:
        return "medium"
    if score < 95.1:
        return "minimal"
    return "ok"


def adaptive_cursor_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_adaptive_cursor_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-cursor-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
