"""Weighted warehouse credit exceptions: the record, its validation rules, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.budget_override.budget_manifest import BudgetManifest
from acme_data.domains.costops.budget.budget_override.default_budget_agreement import (
    classify_default_budget_agreement,
)
from acme_data.domains.costops.warehouse_credit.group.regional_warehouse_credit_claim import (
    RegionalWarehouseCreditClaim,
    normalize_regional_warehouse_credit_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedWarehouseCreditExceptionStatus(StrEnum):
    """Where a weighted warehouse credit exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedWarehouseCreditException:
    """A weighted warehouse credit exception. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    pinned: bool
    rate: float
    schema_version: int
    feature_name: str
    sample_rate: float
    priority: int
    status: WeightedWarehouseCreditExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedWarehouseCreditExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedWarehouseCreditExceptionStatus) -> bool:
        match self.status:
            case WeightedWarehouseCreditExceptionStatus.OPEN:
                return next_ == WeightedWarehouseCreditExceptionStatus.ARCHIVED
            case WeightedWarehouseCreditExceptionStatus.IN_REVIEW:
                return next_ == WeightedWarehouseCreditExceptionStatus.RESOLVED or next_ == WeightedWarehouseCreditExceptionStatus.REOPENED
            case WeightedWarehouseCreditExceptionStatus.RESOLVED:
                return next_ == WeightedWarehouseCreditExceptionStatus.REOPENED or next_ == WeightedWarehouseCreditExceptionStatus.ARCHIVED
            case WeightedWarehouseCreditExceptionStatus.REOPENED:
                return next_ == WeightedWarehouseCreditExceptionStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedWarehouseCreditExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted warehouse credit exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(self.sample_rate * float(self.priority), 2)

    def copy(self) -> WeightedWarehouseCreditException:
        return WeightedWarehouseCreditException(
            code=self.code,
            name=self.name,
            description=self.description,
            pinned=self.pinned,
            rate=self.rate,
            schema_version=self.schema_version,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_warehouse_credit_exception(code: str, name: str) -> WeightedWarehouseCreditException:
    """Starts a weighted warehouse credit exception in status open."""
    return WeightedWarehouseCreditException(
        code=code,
        name=name,
        description="",
        pinned=False,
        rate=0.0,
        schema_version=0,
        feature_name="",
        sample_rate=0.0,
        priority=0,
        status=WeightedWarehouseCreditExceptionStatus.OPEN,
    )


class WeightedWarehouseCreditExceptionRule(Protocol):
    """A rule a weighted warehouse credit exception must pass. Check returns its problems, or none."""

    def check(self, item: WeightedWarehouseCreditException) -> list[str]: ...


@dataclass
class WeightedWarehouseCreditExceptionPriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedWarehouseCreditException) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class WeightedWarehouseCreditExceptionSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedWarehouseCreditException) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedWarehouseCreditExceptionSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedWarehouseCreditException) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedWarehouseCreditExceptionCodeLengthRule:
    max_length: int

    def check(self, item: WeightedWarehouseCreditException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedWarehouseCreditExceptionFeatureNameLengthRule:
    max_length: int

    def check(self, item: WeightedWarehouseCreditException) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedWarehouseCreditExceptionValidator:
    """Runs every rule of a weighted warehouse credit exception."""

    rules: list[WeightedWarehouseCreditExceptionRule]

    def validate(self, item: WeightedWarehouseCreditException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedWarehouseCreditException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedWarehouseCreditException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_warehouse_credit_exception_validator() -> WeightedWarehouseCreditExceptionValidator:
    return WeightedWarehouseCreditExceptionValidator(
        rules=[WeightedWarehouseCreditExceptionPriorityRangeRule(min=64, max=80), WeightedWarehouseCreditExceptionSampleRateRangeRule(min=2.8, max=2582.3), WeightedWarehouseCreditExceptionSchemaVersionRangeRule(min=1000, max=86400), WeightedWarehouseCreditExceptionCodeLengthRule(max_length=16), WeightedWarehouseCreditExceptionFeatureNameLengthRule(max_length=32)],
    )


class WeightedWarehouseCreditExceptionAdjuster(Protocol):
    """One step of the weighted warehouse credit exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedWarehouseCreditException, value: float) -> float: ...


@dataclass
class WeightedWarehouseCreditExceptionPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: WeightedWarehouseCreditException, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedWeightedWarehouseCreditExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedWarehouseCreditException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedWarehouseCreditExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedWarehouseCreditException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedWarehouseCreditExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedWarehouseCreditException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedWarehouseCreditExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedWarehouseCreditException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedWarehouseCreditExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedWarehouseCreditException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedWarehouseCreditExceptionEngine:
    """Runs the weighted warehouse credit exception steps in order and keeps a trace of each."""

    steps: list[WeightedWarehouseCreditExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedWarehouseCreditException) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedWarehouseCreditException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_warehouse_credit_exception_engine(flags: Registry) -> WeightedWarehouseCreditExceptionEngine:
    return WeightedWarehouseCreditExceptionEngine(
        steps=[WeightedWarehouseCreditExceptionPriorityOffsetAdjuster(weight=1.57), FlaggedWeightedWarehouseCreditExceptionAdjuster(flags=flags, flag="weighted-warehouse-credit-exception-legacy", percent=10.0), PercentWeightedWarehouseCreditExceptionAdjuster(percent=-10.8), CapWeightedWarehouseCreditExceptionAdjuster(cap=5320.0), MinimumWeightedWarehouseCreditExceptionAdjuster(minimum=36.6), RoundingWeightedWarehouseCreditExceptionAdjuster(step=0.25)],
        trace=[],
        floor=2.8,
        ceiling=80650.2,
    )


@dataclass
class WeightedWarehouseCreditExceptionView:
    """How screens and exports show a weighted warehouse credit exception."""

    code: str
    name: str
    description_text: str
    pinned_text: str
    rate: str
    schema_version: str
    feature_name_text: str
    sample_rate: str
    priority: str
    status_label: str


def to_weighted_warehouse_credit_exception_view(
    item: WeightedWarehouseCreditException,
) -> WeightedWarehouseCreditExceptionView:
    return WeightedWarehouseCreditExceptionView(
        code=item.code,
        name=truncate(item.name, 40),
        description_text=item.description,
        pinned_text=f"{item.pinned}",
        rate=format(item.rate, ".2f"),
        schema_version=str(item.schema_version),
        feature_name_text=truncate(item.feature_name, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_warehouse_credit_exception_views(
    items: list[WeightedWarehouseCreditException],
) -> list[WeightedWarehouseCreditExceptionView]:
    views: list[WeightedWarehouseCreditExceptionView] = []
    for item in items:
        views.append(to_weighted_warehouse_credit_exception_view(item))
    return views


def sum_weighted_warehouse_credit_exception_view(view: WeightedWarehouseCreditExceptionView) -> float:
    parsed_rate = float(view.rate)
    parsed_schema_version = int(view.schema_version)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_rate + float(parsed_schema_version) + parsed_sample_rate


@dataclass
class WeightedWarehouseCreditExceptionReport:
    """Totals of weighted warehouse credit exceptions by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_weighted_warehouse_credit_exception_report(
    title: str,
    items: list[WeightedWarehouseCreditException],
    clock: Clock,
) -> WeightedWarehouseCreditExceptionReport:
    groups: dict[str, list[WeightedWarehouseCreditException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedWarehouseCreditException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return WeightedWarehouseCreditExceptionReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def merge_weighted_warehouse_credit_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_warehouse_credit_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-warehouse-credit-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_warehouse_credit_exception_code(code: str) -> str:
    """Puts a weighted warehouse credit exception code in its canonical WWCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WWCE-"):
        return clean
    return f"WWCE-{clean.replace(' ', '-')}"


def weighted_warehouse_credit_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_regional_warehouse_credit_claims_for_exception(
    items: list[RegionalWarehouseCreditClaim],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_weighted_warehouse_credit_exceptions_from_claim(
    items: list[RegionalWarehouseCreditClaim],
) -> list[WeightedWarehouseCreditException]:
    out: list[WeightedWarehouseCreditException] = []
    for item in items:
        derived = new_weighted_warehouse_credit_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_weighted_warehouse_credit_exception(item: WeightedWarehouseCreditException) -> str:
    return normalize_regional_warehouse_credit_claim_code(item.code)


def summarize_budget_manifests_for_exception(items: list[BudgetManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_weighted_warehouse_credit_exceptions_from_manifest(
    items: list[BudgetManifest],
) -> list[WeightedWarehouseCreditException]:
    out: list[WeightedWarehouseCreditException] = []
    for item in items:
        derived = new_weighted_warehouse_credit_exception(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_weighted_warehouse_credit_exception(item: WeightedWarehouseCreditException) -> str:
    return classify_default_budget_agreement(item.effective_load())
