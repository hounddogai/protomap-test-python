"""Manual profile adjustments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ManualProfileAdjustmentStatus(StrEnum):
    """Where a manual profile adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualProfileAdjustment:
    """A manual profile adjustment as the profile team keeps it."""

    code: str
    name: str
    retries: int
    schema_version: int
    approved: bool
    cost: float
    archived: bool
    sequence: int
    status: ManualProfileAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualProfileAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualProfileAdjustmentStatus) -> bool:
        match self.status:
            case ManualProfileAdjustmentStatus.CREATED:
                return next_ == ManualProfileAdjustmentStatus.PUBLISHED or next_ == ManualProfileAdjustmentStatus.RETIRED
            case ManualProfileAdjustmentStatus.VALIDATED:
                return next_ == ManualProfileAdjustmentStatus.PUBLISHED
            case ManualProfileAdjustmentStatus.PUBLISHED:
                match next_:
                    case ManualProfileAdjustmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualProfileAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual profile adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(float(self.schema_version) - self.cost, 2)

    def copy(self) -> ManualProfileAdjustment:
        return ManualProfileAdjustment(
            code=self.code,
            name=self.name,
            retries=self.retries,
            schema_version=self.schema_version,
            approved=self.approved,
            cost=self.cost,
            archived=self.archived,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_profile_adjustment(code: str, name: str) -> ManualProfileAdjustment:
    """Starts a manual profile adjustment in status created."""
    return ManualProfileAdjustment(
        code=code,
        name=name,
        retries=0,
        schema_version=0,
        approved=False,
        cost=0.0,
        archived=False,
        sequence=0,
        status=ManualProfileAdjustmentStatus.CREATED,
    )


class ManualProfileAdjustmentRule(Protocol):
    """A rule a manual profile adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ManualProfileAdjustment) -> list[str]: ...


@dataclass
class ManualProfileAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: ManualProfileAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualProfileAdjustmentRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ManualProfileAdjustment) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ManualProfileAdjustmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: ManualProfileAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class ManualProfileAdjustmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ManualProfileAdjustment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ManualProfileAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ManualProfileAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualProfileAdjustmentValidator:
    """Runs every rule of a manual profile adjustment."""

    rules: list[ManualProfileAdjustmentRule]

    def validate(self, item: ManualProfileAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualProfileAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualProfileAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_profile_adjustment_validator() -> ManualProfileAdjustmentValidator:
    return ManualProfileAdjustmentValidator(
        rules=[ManualProfileAdjustmentRequiredCodeRule(message="manual profile adjustment needs this field"), ManualProfileAdjustmentRetriesRangeRule(min=3600, max=86400), ManualProfileAdjustmentAllowedNameRule(allowed=["scheduled", "capped", "default"]), ManualProfileAdjustmentSequenceRangeRule(min=120, max=3600), ManualProfileAdjustmentCodePrefixRule(prefix="Q")],
    )


class ManualProfileAdjustmentStep(Protocol):
    """One step of the manual profile adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualProfileAdjustment, value: float) -> float: ...


@dataclass
class MinimumManualProfileAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualProfileAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualProfileAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualProfileAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameManualProfileAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualProfileAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualProfileAdjustmentCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: ManualProfileAdjustment, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CapManualProfileAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualProfileAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualProfileAdjustmentEngine:
    """Runs the manual profile adjustment steps in order and keeps a trace of each."""

    steps: list[ManualProfileAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualProfileAdjustment) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualProfileAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_profile_adjustment_engine() -> ManualProfileAdjustmentEngine:
    return ManualProfileAdjustmentEngine(
        steps=[MinimumManualProfileAdjustmentAdjuster(minimum=4.5), TieredManualProfileAdjustmentAdjuster(bounds=[2764.0, 7128.0, 8187.0, 8360.0], rates=[0.87, 1.18, 0.93, 0.98]), NameManualProfileAdjustmentAdjuster(factors={"south": 1.1}), ManualProfileAdjustmentCostOffsetAdjuster(weight=1.26), CapManualProfileAdjustmentAdjuster(cap=8875.0)],
        trace=[],
        floor=3.1,
        ceiling=4018.7,
    )


@dataclass
class ManualProfileAdjustmentView:
    """How screens and exports show a manual profile adjustment."""

    code: str
    name: str
    retries_text: str
    schema_version_text: str
    approved_text: str
    cost_text: str
    archived: str
    sequence: str
    status_label: str


def to_manual_profile_adjustment_view(item: ManualProfileAdjustment) -> ManualProfileAdjustmentView:
    return ManualProfileAdjustmentView(
        code=item.code,
        name=item.name,
        retries_text=str(item.retries),
        schema_version_text=str(item.schema_version),
        approved_text=f"{item.approved}",
        cost_text=format(item.cost, ".2f"),
        archived=f"{item.archived}",
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_manual_profile_adjustment_views(items: list[ManualProfileAdjustment]) -> list[ManualProfileAdjustmentView]:
    views: list[ManualProfileAdjustmentView] = []
    for item in items:
        views.append(to_manual_profile_adjustment_view(item))
    return views


def sum_manual_profile_adjustment_view(view: ManualProfileAdjustmentView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_schema_version = int(view.schema_version_text)
    parsed_cost = float(view.cost_text)
    return float(parsed_retries) + float(parsed_schema_version) + parsed_cost


def merge_manual_profile_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_profile_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_profile_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90475.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90475.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_manual_profile_adjustment(score: float) -> str:
    """Names the band a manual profile adjustment score falls in."""
    if score < 67.7:
        return "ok"
    if score < 81.5:
        return "medium"
    return "low"
