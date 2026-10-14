"""Lenient budget items: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.threshold.global_query_cost_threshold import GlobalQueryCostThreshold
from acme_data.domains.costops.query_cost.threshold.query_cost_batch import classify_query_cost_batch
from acme_data.domains.costops.storage_tier.cycle.legacy_storage_tier_record import LegacyStorageTierRecord
from acme_data.domains.costops.storage_tier.cycle.storage_tier_cycle import normalize_storage_tier_cycle_code
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientBudgetItemStatus(StrEnum):
    """Where a lenient budget item is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientBudgetItem:
    """A lenient budget item as the budget team keeps it."""

    code: str
    name: str
    attempts: int
    cost: float
    duration_minutes: int
    status: LenientBudgetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientBudgetItemStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientBudgetItemStatus) -> bool:
        match self.status:
            case LenientBudgetItemStatus.OPEN:
                match next_:
                    case LenientBudgetItemStatus.RESOLVED:
                        return True
                return False
            case LenientBudgetItemStatus.IN_REVIEW:
                return next_ == LenientBudgetItemStatus.REOPENED
            case LenientBudgetItemStatus.RESOLVED:
                match next_:
                    case LenientBudgetItemStatus.REOPENED | LenientBudgetItemStatus.ARCHIVED:
                        return True
                return False
            case LenientBudgetItemStatus.REOPENED:
                return next_ == LenientBudgetItemStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientBudgetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient budget item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient budget item'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.cost + float(self.duration_minutes), 2)

    def copy(self) -> LenientBudgetItem:
        return LenientBudgetItem(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            cost=self.cost,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_budget_item(code: str, name: str) -> LenientBudgetItem:
    """Starts a lenient budget item in status open."""
    return LenientBudgetItem(
        code=code,
        name=name,
        attempts=0,
        cost=0.0,
        duration_minutes=0,
        status=LenientBudgetItemStatus.OPEN,
    )


class LenientBudgetItemRule(Protocol):
    """A rule a lenient budget item must pass. Check returns its problems, or none."""

    def check(self, item: LenientBudgetItem) -> list[str]: ...


@dataclass
class LenientBudgetItemAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientBudgetItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class LenientBudgetItemRequiredCodeRule:
    message: str

    def check(self, item: LenientBudgetItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetItemCostRangeRule:
    min: float
    max: float

    def check(self, item: LenientBudgetItem) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LenientBudgetItemRequiredNameRule:
    message: str

    def check(self, item: LenientBudgetItem) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetItemCodeLengthRule:
    max_length: int

    def check(self, item: LenientBudgetItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBudgetItemValidator:
    """Runs every rule of a lenient budget item."""

    rules: list[LenientBudgetItemRule]

    def validate(self, item: LenientBudgetItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientBudgetItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientBudgetItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_budget_item_validator() -> LenientBudgetItemValidator:
    return LenientBudgetItemValidator(
        rules=[LenientBudgetItemAllowedCodeRule(allowed=["weighted", "global"]), LenientBudgetItemRequiredCodeRule(message="lenient budget item needs an entry"), LenientBudgetItemCostRangeRule(min=6.9, max=3512.6), LenientBudgetItemRequiredNameRule(message="lenient budget item needs an entry"), LenientBudgetItemCodeLengthRule(max_length=120)],
    )


class LenientBudgetItemStep(Protocol):
    """One step of the lenient budget item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientBudgetItem, value: float) -> float: ...


@dataclass
class MinimumLenientBudgetItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientBudgetItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientBudgetItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientBudgetItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientBudgetItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientBudgetItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientBudgetItemEngine:
    """Runs the lenient budget item steps in order and keeps a trace of each."""

    steps: list[LenientBudgetItemStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientBudgetItem) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[LenientBudgetItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_budget_item_engine(flags: Registry) -> LenientBudgetItemEngine:
    return LenientBudgetItemEngine(
        steps=[MinimumLenientBudgetItemAdjuster(minimum=36.5), TieredLenientBudgetItemAdjuster(bounds=[4742.0, 5255.0, 7792.0], rates=[1.04, 0.97, 1.14]), FlaggedLenientBudgetItemAdjuster(flags=flags, flag="lenient-budget-item-manual", percent=-1.5)],
        trace=[],
        floor=3.8,
        ceiling=19983.3,
    )


@dataclass
class LenientBudgetItemView:
    """How screens and exports show a lenient budget item."""

    code_text: str
    name: str
    attempts: str
    cost: str
    duration_minutes_text: str
    status_label: str


def to_lenient_budget_item_view(item: LenientBudgetItem) -> LenientBudgetItemView:
    return LenientBudgetItemView(
        code_text=item.code,
        name=truncate(item.name, 80),
        attempts=str(item.attempts),
        cost=format(item.cost, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_budget_item_views(items: list[LenientBudgetItem]) -> list[LenientBudgetItemView]:
    views: list[LenientBudgetItemView] = []
    for item in items:
        views.append(to_lenient_budget_item_view(item))
    return views


def sum_lenient_budget_item_view(view: LenientBudgetItemView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_cost = float(view.cost)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_attempts) + parsed_cost + float(parsed_duration_minutes)


def classify_lenient_budget_item(score: float) -> str:
    """Names the band a lenient budget item score falls in."""
    if score < 12.3:
        return "elevated"
    if score < 33.7:
        return "low"
    if score < 50.1:
        return "critical"
    return "medium"


def probe_lenient_budget_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-budget-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_budget_item_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_legacy_storage_tier_records_for_item(items: list[LegacyStorageTierRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_budget_items_from_record(items: list[LegacyStorageTierRecord]) -> list[LenientBudgetItem]:
    out: list[LenientBudgetItem] = []
    for item in items:
        derived = new_lenient_budget_item(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_lenient_budget_item(item: LenientBudgetItem) -> str:
    return normalize_storage_tier_cycle_code(item.code)


def summarize_global_query_cost_thresholds_for_item(items: list[GlobalQueryCostThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_lenient_budget_items_from_threshold(items: list[GlobalQueryCostThreshold]) -> list[LenientBudgetItem]:
    out: list[LenientBudgetItem] = []
    for item in items:
        derived = new_lenient_budget_item(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_lenient_budget_item(item: LenientBudgetItem) -> str:
    return classify_query_cost_batch(item.weighted_value())
