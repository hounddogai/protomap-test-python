"""Adaptive masking rule rollups: the record, its validation rules, calculation, views, reports, and policies."""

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


class AdaptiveMaskingRuleRollupStatus(StrEnum):
    """Where a adaptive masking rule rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveMaskingRuleRollup:
    """One adaptive masking rule rollup, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    title: str
    category: str
    dataset_id: str
    currency: str
    name: str
    null_ratio: float
    revision: int
    locale: str
    status: AdaptiveMaskingRuleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMaskingRuleRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMaskingRuleRollupStatus) -> bool:
        match self.status:
            case AdaptiveMaskingRuleRollupStatus.PLANNED:
                match next_:
                    case AdaptiveMaskingRuleRollupStatus.COMPLETED:
                        return True
                return False
            case AdaptiveMaskingRuleRollupStatus.SCHEDULED:
                match next_:
                    case AdaptiveMaskingRuleRollupStatus.CANCELLED:
                        return True
                return False
            case AdaptiveMaskingRuleRollupStatus.IN_PROGRESS:
                return next_ == AdaptiveMaskingRuleRollupStatus.COMPLETED
            case AdaptiveMaskingRuleRollupStatus.COMPLETED:
                match next_:
                    case AdaptiveMaskingRuleRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveMaskingRuleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive masking rule rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'adaptive masking rule rollup'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.revision) * self.null_ratio, 2)

    def copy(self) -> AdaptiveMaskingRuleRollup:
        return AdaptiveMaskingRuleRollup(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            title=self.title,
            category=self.category,
            dataset_id=self.dataset_id,
            currency=self.currency,
            name=self.name,
            null_ratio=self.null_ratio,
            revision=self.revision,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_masking_rule_rollup(code: str, label: str) -> AdaptiveMaskingRuleRollup:
    """Starts a adaptive masking rule rollup in status planned."""
    return AdaptiveMaskingRuleRollup(
        code=code,
        label=label,
        attributes={},
        title="",
        category="",
        dataset_id="",
        currency="",
        name="",
        null_ratio=0.0,
        revision=0,
        locale="",
        status=AdaptiveMaskingRuleRollupStatus.PLANNED,
    )


class AdaptiveMaskingRuleRollupRule(Protocol):
    """A rule a adaptive masking rule rollup must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMaskingRuleRollup) -> list[str]: ...


@dataclass
class AdaptiveMaskingRuleRollupCategoryLengthRule:
    max_length: int

    def check(self, item: AdaptiveMaskingRuleRollup) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMaskingRuleRollupTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveMaskingRuleRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMaskingRuleRollupCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveMaskingRuleRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMaskingRuleRollupRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveMaskingRuleRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMaskingRuleRollupLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveMaskingRuleRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMaskingRuleRollupValidator:
    """Runs every rule of a adaptive masking rule rollup."""

    rules: list[AdaptiveMaskingRuleRollupRule]

    def validate(self, item: AdaptiveMaskingRuleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveMaskingRuleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMaskingRuleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_masking_rule_rollup_validator() -> AdaptiveMaskingRuleRollupValidator:
    return AdaptiveMaskingRuleRollupValidator(
        rules=[AdaptiveMaskingRuleRollupCategoryLengthRule(max_length=3600), AdaptiveMaskingRuleRollupTitleLengthRule(max_length=1000), AdaptiveMaskingRuleRollupCodeLengthRule(max_length=1000), AdaptiveMaskingRuleRollupRequiredLabelRule(message="adaptive masking rule rollup needs an entry"), AdaptiveMaskingRuleRollupLabelLengthRule(max_length=3600)],
    )


class AdaptiveMaskingRuleRollupFactor(Protocol):
    """One step of the adaptive masking rule rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveMaskingRuleRollup, value: float) -> float: ...


@dataclass
class RoundingAdaptiveMaskingRuleRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveMaskingRuleRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveMaskingRuleRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveMaskingRuleRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAdaptiveMaskingRuleRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveMaskingRuleRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveMaskingRuleRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveMaskingRuleRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveMaskingRuleRollupEngine:
    """Runs the adaptive masking rule rollup steps in order and keeps a trace of each."""

    steps: list[AdaptiveMaskingRuleRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveMaskingRuleRollup) -> float:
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

    def evaluate_all(self, items: list[AdaptiveMaskingRuleRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_masking_rule_rollup_engine(flags: Registry) -> AdaptiveMaskingRuleRollupEngine:
    return AdaptiveMaskingRuleRollupEngine(
        steps=[RoundingAdaptiveMaskingRuleRollupAdjuster(step=0.05), PercentAdaptiveMaskingRuleRollupAdjuster(percent=-17.4), FlaggedAdaptiveMaskingRuleRollupAdjuster(flags=flags, flag="adaptive-masking-rule-rollup-default", percent=5.3), CapAdaptiveMaskingRuleRollupAdjuster(cap=5196.0)],
        trace=[],
        floor=1.0,
        ceiling=57638.1,
    )


@dataclass
class AdaptiveMaskingRuleRollupView:
    """How screens and exports show a adaptive masking rule rollup."""

    code_text: str
    label: str
    title: str
    category: str
    dataset_id_text: str
    currency_text: str
    name: str
    null_ratio_text: str
    revision: str
    locale: str
    status_label: str


def to_adaptive_masking_rule_rollup_view(item: AdaptiveMaskingRuleRollup) -> AdaptiveMaskingRuleRollupView:
    return AdaptiveMaskingRuleRollupView(
        code_text=item.code,
        label=truncate(item.label, 120),
        title=item.title,
        category=item.category,
        dataset_id_text=item.dataset_id,
        currency_text=truncate(item.currency, 40),
        name=truncate(item.name, 40),
        null_ratio_text=format(item.null_ratio, ".2f"),
        revision=str(item.revision),
        locale=truncate(item.locale, 120),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_masking_rule_rollup_views(
    items: list[AdaptiveMaskingRuleRollup],
) -> list[AdaptiveMaskingRuleRollupView]:
    views: list[AdaptiveMaskingRuleRollupView] = []
    for item in items:
        views.append(to_adaptive_masking_rule_rollup_view(item))
    return views


def sum_adaptive_masking_rule_rollup_view(view: AdaptiveMaskingRuleRollupView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_revision = int(view.revision)
    return parsed_null_ratio + float(parsed_revision)


@dataclass
class AdaptiveMaskingRuleRollupReport:
    """Totals of adaptive masking rule rollups by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_adaptive_masking_rule_rollup_report(
    title: str,
    items: list[AdaptiveMaskingRuleRollup],
    clock: Clock,
) -> AdaptiveMaskingRuleRollupReport:
    groups: dict[str, list[AdaptiveMaskingRuleRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveMaskingRuleRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return AdaptiveMaskingRuleRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_masking_rule_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_adaptive_masking_rule_rollup(score: float) -> str:
    """Names the band a adaptive masking rule rollup score falls in."""
    if score < 34.7:
        return "high"
    if score < 54.5:
        return "watch"
    if score < 61.3:
        return "ok"
    return "elevated"


def merge_adaptive_masking_rule_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
