"""Weighted access request rollups: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.rollup.audit_agreement import AuditAgreement
from acme_data.domains.governance.audit.rollup.batched_audit_reservation import classify_batched_audit_reservation
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class WeightedAccessRequestRollupStatus(StrEnum):
    """Where a weighted access request rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedAccessRequestRollup:
    """The record of a weighted access request rollup and its current status."""

    code: str
    name: str
    feature_name: str
    category: str
    margin: float
    limit: int
    bytes_scanned: int
    budget: float
    status: WeightedAccessRequestRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAccessRequestRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedAccessRequestRollupStatus) -> bool:
        match self.status:
            case WeightedAccessRequestRollupStatus.REQUESTED:
                return next_ == WeightedAccessRequestRollupStatus.REVOKED or next_ == WeightedAccessRequestRollupStatus.EXPIRED
            case WeightedAccessRequestRollupStatus.GRANTED:
                return next_ == WeightedAccessRequestRollupStatus.REVOKED or next_ == WeightedAccessRequestRollupStatus.EXPIRED
            case WeightedAccessRequestRollupStatus.REVOKED:
                match next_:
                    case WeightedAccessRequestRollupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedAccessRequestRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted access request rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.limit) + float(self.bytes_scanned), 2)

    def copy(self) -> WeightedAccessRequestRollup:
        return WeightedAccessRequestRollup(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            category=self.category,
            margin=self.margin,
            limit=self.limit,
            bytes_scanned=self.bytes_scanned,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_access_request_rollup(code: str, name: str) -> WeightedAccessRequestRollup:
    """Starts a weighted access request rollup in status requested."""
    return WeightedAccessRequestRollup(
        code=code,
        name=name,
        feature_name="",
        category="",
        margin=0.0,
        limit=0,
        bytes_scanned=0,
        budget=0.0,
        status=WeightedAccessRequestRollupStatus.REQUESTED,
    )


class WeightedAccessRequestRollupRule(Protocol):
    """A rule a weighted access request rollup must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAccessRequestRollup) -> list[str]: ...


@dataclass
class WeightedAccessRequestRollupRequiredCategoryRule:
    message: str

    def check(self, item: WeightedAccessRequestRollup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAccessRequestRollupRequiredNameRule:
    message: str

    def check(self, item: WeightedAccessRequestRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAccessRequestRollupMarginRangeRule:
    min: float
    max: float

    def check(self, item: WeightedAccessRequestRollup) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class WeightedAccessRequestRollupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: WeightedAccessRequestRollup) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class WeightedAccessRequestRollupFeatureNameLengthRule:
    max_length: int

    def check(self, item: WeightedAccessRequestRollup) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAccessRequestRollupCodePrefixRule:
    prefix: str

    def check(self, item: WeightedAccessRequestRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedAccessRequestRollupValidator:
    """Runs every rule of a weighted access request rollup."""

    rules: list[WeightedAccessRequestRollupRule]

    def validate(self, item: WeightedAccessRequestRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedAccessRequestRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAccessRequestRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_access_request_rollup_validator() -> WeightedAccessRequestRollupValidator:
    return WeightedAccessRequestRollupValidator(
        rules=[WeightedAccessRequestRollupRequiredCategoryRule(message="weighted access request rollup needs a value"), WeightedAccessRequestRollupRequiredNameRule(message="weighted access request rollup needs a value"), WeightedAccessRequestRollupMarginRangeRule(min=6.5, max=69.4), WeightedAccessRequestRollupBudgetRangeRule(min=0.1, max=2445.8), WeightedAccessRequestRollupFeatureNameLengthRule(max_length=255), WeightedAccessRequestRollupCodePrefixRule(prefix="X")],
    )


class WeightedAccessRequestRollupModifier(Protocol):
    """One step of the weighted access request rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAccessRequestRollup, value: float) -> float: ...


@dataclass
class TieredWeightedAccessRequestRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedAccessRequestRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryWeightedAccessRequestRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: WeightedAccessRequestRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedAccessRequestRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedAccessRequestRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedAccessRequestRollupEngine:
    """Runs the weighted access request rollup steps in order and keeps a trace of each."""

    steps: list[WeightedAccessRequestRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedAccessRequestRollup) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[WeightedAccessRequestRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_access_request_rollup_engine() -> WeightedAccessRequestRollupEngine:
    return WeightedAccessRequestRollupEngine(
        steps=[TieredWeightedAccessRequestRollupAdjuster(bounds=[1516.0, 3332.0, 6760.0], rates=[1.12, 1.1, 1.07]), CategoryWeightedAccessRequestRollupAdjuster(factors={"online": 1.29}), CapWeightedAccessRequestRollupAdjuster(cap=12222.0)],
        trace=[],
        floor=3.6,
        ceiling=27264.2,
    )


@dataclass
class WeightedAccessRequestRollupView:
    """How screens and exports show a weighted access request rollup."""

    code: str
    name_text: str
    feature_name: str
    category: str
    margin_text: str
    limit: str
    bytes_scanned: str
    budget: str
    status_label: str


def to_weighted_access_request_rollup_view(item: WeightedAccessRequestRollup) -> WeightedAccessRequestRollupView:
    return WeightedAccessRequestRollupView(
        code=item.code,
        name_text=item.name,
        feature_name=item.feature_name,
        category=truncate(item.category, 64),
        margin_text=format(item.margin, ".2f"),
        limit=str(item.limit),
        bytes_scanned=str(item.bytes_scanned),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_access_request_rollup_views(
    items: list[WeightedAccessRequestRollup],
) -> list[WeightedAccessRequestRollupView]:
    views: list[WeightedAccessRequestRollupView] = []
    for item in items:
        views.append(to_weighted_access_request_rollup_view(item))
    return views


def sum_weighted_access_request_rollup_view(view: WeightedAccessRequestRollupView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_limit = int(view.limit)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_margin + float(parsed_limit) + float(parsed_bytes_scanned)


def normalize_weighted_access_request_rollup_code(code: str) -> str:
    """Puts a weighted access request rollup code in its canonical WARR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WARR-"):
        return clean
    return f"WARR-{clean.replace(' ', '-')}"


def classify_weighted_access_request_rollup(score: float) -> str:
    """Names the band a weighted access request rollup score falls in."""
    if score < 20.9:
        return "minimal"
    if score < 25.5:
        return "critical"
    if score < 42.3:
        return "ok"
    if score < 42.8:
        return "medium"
    return "elevated"


def merge_weighted_access_request_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_audit_agreements_for_rollup(items: list[AuditAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_weighted_access_request_rollups_from_agreement(
    items: list[AuditAgreement],
) -> list[WeightedAccessRequestRollup]:
    out: list[WeightedAccessRequestRollup] = []
    for item in items:
        derived = new_weighted_access_request_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_weighted_access_request_rollup(item: WeightedAccessRequestRollup) -> str:
    return classify_batched_audit_reservation(item.projected_volume())
