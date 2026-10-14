"""Exposure templates: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.draft.metric_draft import metric_draft_weight
from acme_data.domains.experimentation.metric.draft.metric_preference import MetricPreference
from acme_data.domains.experimentation.variant.snapshot.variant_snapshot import (
    VariantSnapshot,
    variant_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExposureTemplateStatus(StrEnum):
    """Where a exposure template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExposureTemplate:
    """A exposure template as the exposure team keeps it."""

    code: str
    label: str
    ends_at: int
    tags: list[str]
    version: int
    job_id: str
    country: str
    ceiling: float
    status: ExposureTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExposureTemplateStatus) -> bool:
        match self.status:
            case ExposureTemplateStatus.PLANNED:
                return next_ == ExposureTemplateStatus.SCHEDULED or next_ == ExposureTemplateStatus.COMPLETED
            case ExposureTemplateStatus.SCHEDULED:
                return next_ == ExposureTemplateStatus.IN_PROGRESS or next_ == ExposureTemplateStatus.CANCELLED
            case ExposureTemplateStatus.IN_PROGRESS:
                match next_:
                    case ExposureTemplateStatus.COMPLETED:
                        return True
                return False
            case ExposureTemplateStatus.COMPLETED:
                match next_:
                    case ExposureTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.ends_at) + float(self.version), 2)

    def copy(self) -> ExposureTemplate:
        return ExposureTemplate(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            tags=self.tags,
            version=self.version,
            job_id=self.job_id,
            country=self.country,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_exposure_template(code: str, label: str) -> ExposureTemplate:
    """Starts a exposure template in status planned."""
    return ExposureTemplate(
        code=code,
        label=label,
        ends_at=0,
        tags=[],
        version=0,
        job_id="",
        country="",
        ceiling=0.0,
        status=ExposureTemplateStatus.PLANNED,
    )


class ExposureTemplateRule(Protocol):
    """A rule a exposure template must pass. Check returns its problems, or none."""

    def check(self, item: ExposureTemplate) -> list[str]: ...


@dataclass
class ExposureTemplateTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ExposureTemplate) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ExposureTemplateRequiredLabelRule:
    message: str

    def check(self, item: ExposureTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureTemplateLabelLengthRule:
    max_length: int

    def check(self, item: ExposureTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ExposureTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureTemplateCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ExposureTemplate) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ExposureTemplateRequiredCountryRule:
    message: str

    def check(self, item: ExposureTemplate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureTemplateValidator:
    """Runs every rule of a exposure template."""

    rules: list[ExposureTemplateRule]

    def validate(self, item: ExposureTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_template_validator() -> ExposureTemplateValidator:
    return ExposureTemplateValidator(
        rules=[ExposureTemplateTagsLimitRule(max_count=80, banned=["adaptive", "adaptive"]), ExposureTemplateRequiredLabelRule(message="exposure template needs a value"), ExposureTemplateLabelLengthRule(max_length=86400), ExposureTemplateCodePrefixRule(prefix="X"), ExposureTemplateCeilingRangeRule(min=6.4, max=2501.3), ExposureTemplateRequiredCountryRule(message="exposure template needs an entry")],
    )


class ExposureTemplateModifier(Protocol):
    """One step of the exposure template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureTemplate, value: float) -> float: ...


@dataclass
class CountryExposureTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ExposureTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExposureTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapExposureTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumExposureTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExposureTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExposureTemplateEngine:
    """Runs the exposure template steps in order and keeps a trace of each."""

    steps: list[ExposureTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposureTemplate) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_template_engine() -> ExposureTemplateEngine:
    return ExposureTemplateEngine(
        steps=[CountryExposureTemplateAdjuster(factors={"west": 0.77}), RoundingExposureTemplateAdjuster(step=1.0), CapExposureTemplateAdjuster(cap=30738.0), MinimumExposureTemplateAdjuster(minimum=5.2), TieredExposureTemplateAdjuster(bounds=[3150.0, 3572.0, 8567.0], rates=[0.93, 1.11, 0.97])],
        trace=[],
        floor=1.0,
        ceiling=41476.3,
    )


@dataclass
class ExposureTemplateView:
    """How screens and exports show a exposure template."""

    code: str
    label: str
    ends_at_text: str
    version: str
    job_id: str
    country_text: str
    ceiling: str
    status_label: str


def to_exposure_template_view(item: ExposureTemplate) -> ExposureTemplateView:
    return ExposureTemplateView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 120),
        ends_at_text=str(item.ends_at),
        version=str(item.version),
        job_id=truncate(item.job_id, 40),
        country_text=item.country,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_template_views(items: list[ExposureTemplate]) -> list[ExposureTemplateView]:
    views: list[ExposureTemplateView] = []
    for item in items:
        views.append(to_exposure_template_view(item))
    return views


def sum_exposure_template_view(view: ExposureTemplateView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_version = int(view.version)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_ends_at) + float(parsed_version) + parsed_ceiling


@dataclass
class ExposureTemplateReport:
    """Totals of exposure templates by country."""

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


def build_exposure_template_report(
    title: str,
    items: list[ExposureTemplate],
    clock: Clock,
) -> ExposureTemplateReport:
    groups: dict[str, list[ExposureTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ExposureTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_exposure_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_exposure_template_code(code: str) -> str:
    """Puts a exposure template code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"


def exposure_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def exposure_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17682.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17682.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_metric_preferences_for_template(items: list[MetricPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_exposure_templates_from_preference(items: list[MetricPreference]) -> list[ExposureTemplate]:
    out: list[ExposureTemplate] = []
    for item in items:
        derived = new_exposure_template(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_exposure_template(item: ExposureTemplate) -> float:
    return metric_draft_weight(5, True)


def summarize_variant_snapshots_for_template(items: list[VariantSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_exposure_templates_from_snapshot(items: list[VariantSnapshot]) -> list[ExposureTemplate]:
    out: list[ExposureTemplate] = []
    for item in items:
        derived = new_exposure_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_exposure_template(item: ExposureTemplate) -> float:
    return variant_snapshot_weight(4, True)
