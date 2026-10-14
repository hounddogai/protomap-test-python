"""Variant milestones: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.allocation.metric_allocation import metric_allocation_weight
from acme_data.domains.experimentation.metric.allocation.metric_ledger import MetricLedger
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class VariantMilestoneStatus(StrEnum):
    """Where a variant milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class VariantMilestone:
    """One variant milestone, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    sample_rate: float
    owner_id: str
    schema_version: int
    status: VariantMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: VariantMilestoneStatus) -> bool:
        match self.status:
            case VariantMilestoneStatus.CREATED:
                return next_ == VariantMilestoneStatus.VALIDATED or next_ == VariantMilestoneStatus.RETIRED
            case VariantMilestoneStatus.VALIDATED:
                return next_ == VariantMilestoneStatus.RETIRED
            case VariantMilestoneStatus.PUBLISHED:
                match next_:
                    case VariantMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(self.sample_rate + float(self.schema_version), 2)

    def copy(self) -> VariantMilestone:
        return VariantMilestone(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_variant_milestone(code: str, name: str) -> VariantMilestone:
    """Starts a variant milestone in status created."""
    return VariantMilestone(
        code=code,
        name=name,
        external_ref="",
        sample_rate=0.0,
        owner_id="",
        schema_version=0,
        status=VariantMilestoneStatus.CREATED,
    )


class VariantMilestoneRule(Protocol):
    """A rule a variant milestone must pass. Check returns its problems, or none."""

    def check(self, item: VariantMilestone) -> list[str]: ...


@dataclass
class VariantMilestoneSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: VariantMilestone) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class VariantMilestoneRequiredCodeRule:
    message: str

    def check(self, item: VariantMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantMilestoneNameLengthRule:
    max_length: int

    def check(self, item: VariantMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantMilestoneExternalRefLengthRule:
    max_length: int

    def check(self, item: VariantMilestone) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: VariantMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantMilestoneRequiredExternalRefRule:
    message: str

    def check(self, item: VariantMilestone) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantMilestoneValidator:
    """Runs every rule of a variant milestone."""

    rules: list[VariantMilestoneRule]

    def validate(self, item: VariantMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_milestone_validator() -> VariantMilestoneValidator:
    return VariantMilestoneValidator(
        rules=[VariantMilestoneSchemaVersionRangeRule(min=80, max=86400), VariantMilestoneRequiredCodeRule(message="variant milestone needs an entry"), VariantMilestoneNameLengthRule(max_length=80), VariantMilestoneExternalRefLengthRule(max_length=255), VariantMilestoneCodeLengthRule(max_length=255), VariantMilestoneRequiredExternalRefRule(message="variant milestone needs an entry")],
    )


class VariantMilestoneStep(Protocol):
    """One step of the variant milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantMilestone, value: float) -> float: ...


@dataclass
class TieredVariantMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumVariantMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentVariantMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantMilestoneEngine:
    """Runs the variant milestone steps in order and keeps a trace of each."""

    steps: list[VariantMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: VariantMilestone) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_variant_milestone_engine() -> VariantMilestoneEngine:
    return VariantMilestoneEngine(
        steps=[TieredVariantMilestoneAdjuster(bounds=[3205.0, 7377.0, 8345.0], rates=[1.09, 0.93, 1.06]), MinimumVariantMilestoneAdjuster(minimum=26.6), PercentVariantMilestoneAdjuster(percent=-22.4)],
        trace=[],
        floor=3.7,
        ceiling=35821.4,
    )


@dataclass
class VariantMilestoneView:
    """How screens and exports show a variant milestone."""

    code: str
    name: str
    external_ref: str
    sample_rate_text: str
    owner_id: str
    schema_version: str
    status_label: str


def to_variant_milestone_view(item: VariantMilestone) -> VariantMilestoneView:
    return VariantMilestoneView(
        code=item.code,
        name=item.name,
        external_ref=item.external_ref,
        sample_rate_text=format(item.sample_rate, ".2f"),
        owner_id=item.owner_id,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_variant_milestone_views(items: list[VariantMilestone]) -> list[VariantMilestoneView]:
    views: list[VariantMilestoneView] = []
    for item in items:
        views.append(to_variant_milestone_view(item))
    return views


def sum_variant_milestone_view(view: VariantMilestoneView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_schema_version = int(view.schema_version)
    return parsed_sample_rate + float(parsed_schema_version)


def normalize_variant_milestone_code(code: str) -> str:
    """Puts a variant milestone code in its canonical VM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VM-"):
        return clean
    return f"VM-{clean.replace(' ', '-')}"


def classify_variant_milestone(score: float) -> str:
    """Names the band a variant milestone score falls in."""
    if score < 47.9:
        return "watch"
    if score < 49.3:
        return "medium"
    return "critical"


def summarize_metric_ledgers_for_milestone(items: list[MetricLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_variant_milestones_from_ledger(items: list[MetricLedger]) -> list[VariantMilestone]:
    out: list[VariantMilestone] = []
    for item in items:
        derived = new_variant_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_variant_milestone(item: VariantMilestone) -> float:
    return metric_allocation_weight(4, True)
