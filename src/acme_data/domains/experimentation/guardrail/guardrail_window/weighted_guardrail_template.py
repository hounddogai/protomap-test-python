"""Weighted guardrail templates: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.exposure_template.primary_exposure_snapshot import (
    PrimaryExposureSnapshot,
    primary_exposure_snapshot_bucket,
)
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedGuardrailTemplateStatus(StrEnum):
    """Where a weighted guardrail template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedGuardrailTemplate:
    """A weighted guardrail template. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    bytes_scanned: int
    country: str
    timezone: str
    locale: str
    name: str
    retries: int
    owner_team: str
    row_count: int
    status: WeightedGuardrailTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGuardrailTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedGuardrailTemplateStatus) -> bool:
        match self.status:
            case WeightedGuardrailTemplateStatus.NEW:
                match next_:
                    case WeightedGuardrailTemplateStatus.RUNNING:
                        return True
                return False
            case WeightedGuardrailTemplateStatus.QUEUED:
                return next_ == WeightedGuardrailTemplateStatus.RUNNING
            case WeightedGuardrailTemplateStatus.RUNNING:
                match next_:
                    case WeightedGuardrailTemplateStatus.FAILED:
                        return True
                return False
            case WeightedGuardrailTemplateStatus.DONE:
                match next_:
                    case WeightedGuardrailTemplateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedGuardrailTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted guardrail template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted guardrail template'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.retries) * float(self.row_count), 2)

    def copy(self) -> WeightedGuardrailTemplate:
        return WeightedGuardrailTemplate(
            code=self.code,
            title=self.title,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            country=self.country,
            timezone=self.timezone,
            locale=self.locale,
            name=self.name,
            retries=self.retries,
            owner_team=self.owner_team,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_guardrail_template(code: str, title: str) -> WeightedGuardrailTemplate:
    """Starts a weighted guardrail template in status new."""
    return WeightedGuardrailTemplate(
        code=code,
        title=title,
        notes="",
        bytes_scanned=0,
        country="",
        timezone="",
        locale="",
        name="",
        retries=0,
        owner_team="",
        row_count=0,
        status=WeightedGuardrailTemplateStatus.NEW,
    )


class WeightedGuardrailTemplateRule(Protocol):
    """A rule a weighted guardrail template must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGuardrailTemplate) -> list[str]: ...


@dataclass
class WeightedGuardrailTemplateRequiredTitleRule:
    message: str

    def check(self, item: WeightedGuardrailTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailTemplateRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGuardrailTemplate) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class WeightedGuardrailTemplateRequiredCodeRule:
    message: str

    def check(self, item: WeightedGuardrailTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailTemplateRequiredCountryRule:
    message: str

    def check(self, item: WeightedGuardrailTemplate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailTemplateCodePrefixRule:
    prefix: str

    def check(self, item: WeightedGuardrailTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedGuardrailTemplateTitleLengthRule:
    max_length: int

    def check(self, item: WeightedGuardrailTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedGuardrailTemplateValidator:
    """Runs every rule of a weighted guardrail template."""

    rules: list[WeightedGuardrailTemplateRule]

    def validate(self, item: WeightedGuardrailTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedGuardrailTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGuardrailTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_guardrail_template_validator() -> WeightedGuardrailTemplateValidator:
    return WeightedGuardrailTemplateValidator(
        rules=[WeightedGuardrailTemplateRequiredTitleRule(message="weighted guardrail template needs a value"), WeightedGuardrailTemplateRowCountRangeRule(min=32, max=3600), WeightedGuardrailTemplateRequiredCodeRule(message="weighted guardrail template needs this field"), WeightedGuardrailTemplateRequiredCountryRule(message="weighted guardrail template needs a value"), WeightedGuardrailTemplateCodePrefixRule(prefix="OPS"), WeightedGuardrailTemplateTitleLengthRule(max_length=64)],
    )


class WeightedGuardrailTemplateModifier(Protocol):
    """One step of the weighted guardrail template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGuardrailTemplate, value: float) -> float: ...


@dataclass
class WeightedGuardrailTemplateRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: WeightedGuardrailTemplate, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class MinimumWeightedGuardrailTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedGuardrailTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedGuardrailTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedGuardrailTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryWeightedGuardrailTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: WeightedGuardrailTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedGuardrailTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedGuardrailTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedGuardrailTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedGuardrailTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedGuardrailTemplateEngine:
    """Runs the weighted guardrail template steps in order and keeps a trace of each."""

    steps: list[WeightedGuardrailTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedGuardrailTemplate) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[WeightedGuardrailTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_guardrail_template_engine() -> WeightedGuardrailTemplateEngine:
    return WeightedGuardrailTemplateEngine(
        steps=[WeightedGuardrailTemplateRowCountOffsetAdjuster(weight=1.05), MinimumWeightedGuardrailTemplateAdjuster(minimum=5.7), TieredWeightedGuardrailTemplateAdjuster(bounds=[6608.0, 7012.0, 9690.0], rates=[0.94, 0.87, 0.92]), CountryWeightedGuardrailTemplateAdjuster(factors={"central": 1.39}), RoundingWeightedGuardrailTemplateAdjuster(step=0.05), CapWeightedGuardrailTemplateAdjuster(cap=1347.0)],
        trace=[],
        floor=3.2,
        ceiling=77978.4,
    )


def probe_weighted_guardrail_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-guardrail-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_guardrail_template_code(code: str) -> str:
    """Puts a weighted guardrail template code in its canonical WGT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WGT-"):
        return clean
    return f"WGT-{clean.replace(' ', '-')}"


def weighted_guardrail_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_exposure_snapshots_for_template(items: list[PrimaryExposureSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_weighted_guardrail_templates_from_snapshot(
    items: list[PrimaryExposureSnapshot],
) -> list[WeightedGuardrailTemplate]:
    out: list[WeightedGuardrailTemplate] = []
    for item in items:
        derived = new_weighted_guardrail_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_weighted_guardrail_template(item: WeightedGuardrailTemplate) -> str:
    return primary_exposure_snapshot_bucket(item.projected_load())
