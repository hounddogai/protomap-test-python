"""Classification templates: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.mapping.rolling_certification_draft import RollingCertificationDraft
from acme_data.domains.catalogops.certification.mapping.rolling_certification_manifest import (
    classify_rolling_certification_manifest,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ClassificationTemplateStatus(StrEnum):
    """Where a classification template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ClassificationTemplate:
    """A classification template. Its code is unique within a tenant."""

    code: str
    name: str
    attempts: int
    floor_value: float
    margin: float
    pinned: bool
    source: str
    quantity: int
    threshold: float
    active: bool
    segment: str
    status: ClassificationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ClassificationTemplateStatus) -> bool:
        match self.status:
            case ClassificationTemplateStatus.DRAFT:
                return next_ == ClassificationTemplateStatus.ACTIVE or next_ == ClassificationTemplateStatus.SUSPENDED
            case ClassificationTemplateStatus.PENDING:
                match next_:
                    case ClassificationTemplateStatus.CLOSED:
                        return True
                return False
            case ClassificationTemplateStatus.ACTIVE:
                return next_ == ClassificationTemplateStatus.CLOSED
            case ClassificationTemplateStatus.SUSPENDED:
                return next_ == ClassificationTemplateStatus.CLOSED
        return False

    def move_to(self, next_: ClassificationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(self.threshold - float(self.quantity), 2)

    def copy(self) -> ClassificationTemplate:
        return ClassificationTemplate(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            floor_value=self.floor_value,
            margin=self.margin,
            pinned=self.pinned,
            source=self.source,
            quantity=self.quantity,
            threshold=self.threshold,
            active=self.active,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_classification_template(code: str, name: str) -> ClassificationTemplate:
    """Starts a classification template in status draft."""
    return ClassificationTemplate(
        code=code,
        name=name,
        attempts=0,
        floor_value=0.0,
        margin=0.0,
        pinned=False,
        source="",
        quantity=0,
        threshold=0.0,
        active=False,
        segment="",
        status=ClassificationTemplateStatus.DRAFT,
    )


class ClassificationTemplateRule(Protocol):
    """A rule a classification template must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationTemplate) -> list[str]: ...


@dataclass
class ClassificationTemplateAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationTemplate) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationTemplatePinnedGuardRule:
    limit: int

    def check(self, item: ClassificationTemplate) -> list[str]:
        if item.pinned and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ClassificationTemplateSegmentLengthRule:
    max_length: int

    def check(self, item: ClassificationTemplate) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationTemplateMarginRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationTemplate) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ClassificationTemplateValidator:
    """Runs every rule of a classification template."""

    rules: list[ClassificationTemplateRule]

    def validate(self, item: ClassificationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_template_validator() -> ClassificationTemplateValidator:
    return ClassificationTemplateValidator(
        rules=[ClassificationTemplateAttemptsRangeRule(min=16, max=86400), ClassificationTemplatePinnedGuardRule(limit=255), ClassificationTemplateSegmentLengthRule(max_length=255), ClassificationTemplateMarginRangeRule(min=3.2, max=1633.8)],
    )


class ClassificationTemplateAdjuster(Protocol):
    """One step of the classification template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationTemplate, value: float) -> float: ...


@dataclass
class MinimumClassificationTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentClassificationTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceClassificationTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ClassificationTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ClassificationTemplateEngine:
    """Runs the classification template steps in order and keeps a trace of each."""

    steps: list[ClassificationTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationTemplate) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ClassificationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_template_engine() -> ClassificationTemplateEngine:
    return ClassificationTemplateEngine(
        steps=[MinimumClassificationTemplateAdjuster(minimum=44.2), PercentClassificationTemplateAdjuster(percent=6.7), SourceClassificationTemplateAdjuster(factors={"south": 0.99, "online": 1.06, "central": 0.92})],
        trace=[],
        floor=3.7,
        ceiling=38685.1,
    )


@dataclass
class ClassificationTemplateView:
    """How screens and exports show a classification template."""

    code: str
    name_text: str
    attempts: str
    floor_value: str
    margin: str
    pinned: str
    source: str
    quantity: str
    threshold: str
    active: str
    segment: str
    status_label: str


def to_classification_template_view(item: ClassificationTemplate) -> ClassificationTemplateView:
    return ClassificationTemplateView(
        code=item.code,
        name_text=truncate(item.name, 80),
        attempts=str(item.attempts),
        floor_value=format(item.floor_value, ".2f"),
        margin=format(item.margin, ".2f"),
        pinned=f"{item.pinned}",
        source=item.source,
        quantity=str(item.quantity),
        threshold=format(item.threshold, ".2f"),
        active=f"{item.active}",
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_classification_template_views(items: list[ClassificationTemplate]) -> list[ClassificationTemplateView]:
    views: list[ClassificationTemplateView] = []
    for item in items:
        views.append(to_classification_template_view(item))
    return views


def sum_classification_template_view(view: ClassificationTemplateView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_floor_value = float(view.floor_value)
    parsed_margin = float(view.margin)
    return float(parsed_attempts) + parsed_floor_value + parsed_margin


def classification_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_classification_template_code(code: str) -> str:
    """Puts a classification template code in its canonical CT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CT-"):
        return clean
    return f"CT-{clean.replace(' ', '-')}"


def summarize_rolling_certification_drafts_for_template(items: list[RollingCertificationDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_classification_templates_from_draft(
    items: list[RollingCertificationDraft],
) -> list[ClassificationTemplate]:
    out: list[ClassificationTemplate] = []
    for item in items:
        derived = new_classification_template(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_classification_template(item: ClassificationTemplate) -> str:
    return classify_rolling_certification_manifest(item.projected_value())
