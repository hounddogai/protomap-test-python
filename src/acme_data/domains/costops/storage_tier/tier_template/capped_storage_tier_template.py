"""Capped storage tier templates: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.batch.adaptive_query_cost_batch import AdaptiveQueryCostBatch
from acme_data.domains.costops.query_cost.batch.default_query_cost_policy import default_query_cost_policy_bucket
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class CappedStorageTierTemplateStatus(StrEnum):
    """Where a capped storage tier template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedStorageTierTemplate:
    """The record of a capped storage tier template and its current status."""

    code: str
    label: str
    cost: float
    contact_email: str
    version: int
    ratio: float
    category: str
    grace_days: int
    attempts: int
    job_id: str
    notes: str
    status: CappedStorageTierTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStorageTierTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedStorageTierTemplateStatus) -> bool:
        match self.status:
            case CappedStorageTierTemplateStatus.PLANNED:
                return next_ == CappedStorageTierTemplateStatus.IN_PROGRESS or next_ == CappedStorageTierTemplateStatus.COMPLETED
            case CappedStorageTierTemplateStatus.SCHEDULED:
                return next_ == CappedStorageTierTemplateStatus.IN_PROGRESS
            case CappedStorageTierTemplateStatus.IN_PROGRESS:
                match next_:
                    case CappedStorageTierTemplateStatus.CANCELLED:
                        return True
                return False
            case CappedStorageTierTemplateStatus.COMPLETED:
                return next_ == CappedStorageTierTemplateStatus.CANCELLED
        return False

    def move_to(self, next_: CappedStorageTierTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped storage tier template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(float(self.attempts) * self.cost, 2)

    def copy(self) -> CappedStorageTierTemplate:
        return CappedStorageTierTemplate(
            code=self.code,
            label=self.label,
            cost=self.cost,
            contact_email=self.contact_email,
            version=self.version,
            ratio=self.ratio,
            category=self.category,
            grace_days=self.grace_days,
            attempts=self.attempts,
            job_id=self.job_id,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_storage_tier_template(code: str, label: str) -> CappedStorageTierTemplate:
    """Starts a capped storage tier template in status planned."""
    return CappedStorageTierTemplate(
        code=code,
        label=label,
        cost=0.0,
        contact_email="",
        version=0,
        ratio=0.0,
        category="",
        grace_days=0,
        attempts=0,
        job_id="",
        notes="",
        status=CappedStorageTierTemplateStatus.PLANNED,
    )


class CappedStorageTierTemplateRule(Protocol):
    """A rule a capped storage tier template must pass. Check returns its problems, or none."""

    def check(self, item: CappedStorageTierTemplate) -> list[str]: ...


@dataclass
class CappedStorageTierTemplateGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedStorageTierTemplate) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class CappedStorageTierTemplateLabelLengthRule:
    max_length: int

    def check(self, item: CappedStorageTierTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStorageTierTemplateRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedStorageTierTemplate) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class CappedStorageTierTemplateCodePrefixRule:
    prefix: str

    def check(self, item: CappedStorageTierTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedStorageTierTemplateValidator:
    """Runs every rule of a capped storage tier template."""

    rules: list[CappedStorageTierTemplateRule]

    def validate(self, item: CappedStorageTierTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedStorageTierTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStorageTierTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_storage_tier_template_validator() -> CappedStorageTierTemplateValidator:
    return CappedStorageTierTemplateValidator(
        rules=[CappedStorageTierTemplateGraceDaysRangeRule(min=255, max=3600), CappedStorageTierTemplateLabelLengthRule(max_length=120), CappedStorageTierTemplateRatioRangeRule(min=5.2, max=3287.7), CappedStorageTierTemplateCodePrefixRule(prefix="ACM")],
    )


class CappedStorageTierTemplateAdjuster(Protocol):
    """One step of the capped storage tier template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedStorageTierTemplate, value: float) -> float: ...


@dataclass
class CapCappedStorageTierTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedStorageTierTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedStorageTierTemplateAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: CappedStorageTierTemplate, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TieredCappedStorageTierTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedStorageTierTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedStorageTierTemplateEngine:
    """Runs the capped storage tier template steps in order and keeps a trace of each."""

    steps: list[CappedStorageTierTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedStorageTierTemplate) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedStorageTierTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_storage_tier_template_engine() -> CappedStorageTierTemplateEngine:
    return CappedStorageTierTemplateEngine(
        steps=[CapCappedStorageTierTemplateAdjuster(cap=24905.0), CappedStorageTierTemplateAttemptsOffsetAdjuster(weight=1.97), TieredCappedStorageTierTemplateAdjuster(bounds=[1469.0, 2538.0], rates=[0.86, 1.02])],
        trace=[],
        floor=1.8,
        ceiling=55017.7,
    )


@dataclass
class CappedStorageTierTemplateView:
    """How screens and exports show a capped storage tier template."""

    code: str
    label: str
    cost_text: str
    contact_email: str
    version: str
    ratio_text: str
    category: str
    grace_days: str
    attempts: str
    job_id: str
    notes: str
    status_label: str


def to_capped_storage_tier_template_view(item: CappedStorageTierTemplate) -> CappedStorageTierTemplateView:
    return CappedStorageTierTemplateView(
        code=item.code,
        label=item.label,
        cost_text=format(item.cost, ".2f"),
        contact_email=item.contact_email,
        version=str(item.version),
        ratio_text=format(item.ratio, ".2f"),
        category=item.category,
        grace_days=str(item.grace_days),
        attempts=str(item.attempts),
        job_id=item.job_id,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_capped_storage_tier_template_views(
    items: list[CappedStorageTierTemplate],
) -> list[CappedStorageTierTemplateView]:
    views: list[CappedStorageTierTemplateView] = []
    for item in items:
        views.append(to_capped_storage_tier_template_view(item))
    return views


def sum_capped_storage_tier_template_view(view: CappedStorageTierTemplateView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_version = int(view.version)
    parsed_ratio = float(view.ratio_text)
    return parsed_cost + float(parsed_version) + parsed_ratio


def merge_capped_storage_tier_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_storage_tier_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_capped_storage_tier_template_code(code: str) -> str:
    """Puts a capped storage tier template code in its canonical CSTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CSTT-"):
        return clean
    return f"CSTT-{clean.replace(' ', '-')}"


def summarize_adaptive_query_cost_batches_for_template(items: list[AdaptiveQueryCostBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_capped_storage_tier_templates_from_batch(
    items: list[AdaptiveQueryCostBatch],
) -> list[CappedStorageTierTemplate]:
    out: list[CappedStorageTierTemplate] = []
    for item in items:
        derived = new_capped_storage_tier_template(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_capped_storage_tier_template(item: CappedStorageTierTemplate) -> str:
    return default_query_cost_policy_bucket(item.adjusted_total())
