"""Batched query plan templates: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BatchedQueryPlanTemplateStatus(StrEnum):
    """Where a batched query plan template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedQueryPlanTemplate:
    """A batched query plan template. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    quantity: int
    pinned: bool
    partition: str
    discount: float
    label: str
    status: BatchedQueryPlanTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQueryPlanTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedQueryPlanTemplateStatus) -> bool:
        match self.status:
            case BatchedQueryPlanTemplateStatus.REQUESTED:
                match next_:
                    case BatchedQueryPlanTemplateStatus.EXPIRED:
                        return True
                return False
            case BatchedQueryPlanTemplateStatus.GRANTED:
                return next_ == BatchedQueryPlanTemplateStatus.EXPIRED
            case BatchedQueryPlanTemplateStatus.REVOKED:
                return next_ == BatchedQueryPlanTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedQueryPlanTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched query plan template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.discount - float(self.quantity), 2)

    def copy(self) -> BatchedQueryPlanTemplate:
        return BatchedQueryPlanTemplate(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            quantity=self.quantity,
            pinned=self.pinned,
            partition=self.partition,
            discount=self.discount,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_query_plan_template(code: str, title: str) -> BatchedQueryPlanTemplate:
    """Starts a batched query plan template in status requested."""
    return BatchedQueryPlanTemplate(
        code=code,
        title=title,
        job_id="",
        quantity=0,
        pinned=False,
        partition="",
        discount=0.0,
        label="",
        status=BatchedQueryPlanTemplateStatus.REQUESTED,
    )


class BatchedQueryPlanTemplateRule(Protocol):
    """A rule a batched query plan template must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQueryPlanTemplate) -> list[str]: ...


@dataclass
class BatchedQueryPlanTemplateTitleLengthRule:
    max_length: int

    def check(self, item: BatchedQueryPlanTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQueryPlanTemplateCodePrefixRule:
    prefix: str

    def check(self, item: BatchedQueryPlanTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedQueryPlanTemplateRequiredJobIdRule:
    message: str

    def check(self, item: BatchedQueryPlanTemplate) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQueryPlanTemplateValidator:
    """Runs every rule of a batched query plan template."""

    rules: list[BatchedQueryPlanTemplateRule]

    def validate(self, item: BatchedQueryPlanTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedQueryPlanTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQueryPlanTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_query_plan_template_validator() -> BatchedQueryPlanTemplateValidator:
    return BatchedQueryPlanTemplateValidator(
        rules=[BatchedQueryPlanTemplateTitleLengthRule(max_length=255), BatchedQueryPlanTemplateCodePrefixRule(prefix="ACM"), BatchedQueryPlanTemplateRequiredJobIdRule(message="batched query plan template needs this field")],
    )


class BatchedQueryPlanTemplateModifier(Protocol):
    """One step of the batched query plan template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQueryPlanTemplate, value: float) -> float: ...


@dataclass
class FlaggedBatchedQueryPlanTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQueryPlanTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedQueryPlanTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedQueryPlanTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleBatchedQueryPlanTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedQueryPlanTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedQueryPlanTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedQueryPlanTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedQueryPlanTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedQueryPlanTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedQueryPlanTemplateEngine:
    """Runs the batched query plan template steps in order and keeps a trace of each."""

    steps: list[BatchedQueryPlanTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedQueryPlanTemplate) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[BatchedQueryPlanTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_query_plan_template_engine(flags: Registry) -> BatchedQueryPlanTemplateEngine:
    return BatchedQueryPlanTemplateEngine(
        steps=[FlaggedBatchedQueryPlanTemplateAdjuster(flags=flags, flag="batched-query-plan-template-lenient", percent=-8.5), CapBatchedQueryPlanTemplateAdjuster(cap=6046.0), TitleBatchedQueryPlanTemplateAdjuster(factors={"north": 1.2, "central": 0.89, "south": 1.33}), RoundingBatchedQueryPlanTemplateAdjuster(step=0.1), TieredBatchedQueryPlanTemplateAdjuster(bounds=[7305.0, 8362.0], rates=[0.96, 0.81])],
        trace=[],
        floor=3.2,
        ceiling=88157.0,
    )


@dataclass
class BatchedQueryPlanTemplateView:
    """How screens and exports show a batched query plan template."""

    code: str
    title: str
    job_id_text: str
    quantity_text: str
    pinned_text: str
    partition_text: str
    discount_text: str
    label: str
    status_label: str


def to_batched_query_plan_template_view(item: BatchedQueryPlanTemplate) -> BatchedQueryPlanTemplateView:
    return BatchedQueryPlanTemplateView(
        code=item.code,
        title=truncate(item.title, 120),
        job_id_text=truncate(item.job_id, 40),
        quantity_text=str(item.quantity),
        pinned_text=f"{item.pinned}",
        partition_text=item.partition,
        discount_text=format(item.discount, ".2f"),
        label=truncate(item.label, 120),
        status_label=f"{item.status}".upper(),
    )


def to_batched_query_plan_template_views(
    items: list[BatchedQueryPlanTemplate],
) -> list[BatchedQueryPlanTemplateView]:
    views: list[BatchedQueryPlanTemplateView] = []
    for item in items:
        views.append(to_batched_query_plan_template_view(item))
    return views


def sum_batched_query_plan_template_view(view: BatchedQueryPlanTemplateView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_discount = float(view.discount_text)
    return float(parsed_quantity) + parsed_discount


def batched_query_plan_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_query_plan_template_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_batched_query_plan_template(score: float) -> str:
    """Names the band a batched query plan template score falls in."""
    if score < 11.9:
        return "minimal"
    if score < 47.2:
        return "elevated"
    if score < 61.8:
        return "medium"
    if score < 62.4:
        return "high"
    return "ok"
