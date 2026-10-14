"""Primary cell run rules: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.summary.cell_run_checkpoint import cell_run_checkpoint_bucket
from acme_data.domains.notebooks.cell_run.summary.cell_run_claim import CellRunClaim
from acme_data.domains.notebooks.export_item.export_quota.export_slot import ExportSlot
from acme_data.domains.notebooks.export_item.export_quota.strict_export_quota import strict_export_quota_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryCellRunRuleStatus(StrEnum):
    """Where a primary cell run rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryCellRunRule:
    """One primary cell run rule, with what the planners need to act on it."""

    code: str
    label: str
    category: str
    ratio: float
    region: str
    sample_rate: float
    margin: float
    status: PrimaryCellRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCellRunRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCellRunRuleStatus) -> bool:
        match self.status:
            case PrimaryCellRunRuleStatus.CREATED:
                match next_:
                    case PrimaryCellRunRuleStatus.VALIDATED:
                        return True
                return False
            case PrimaryCellRunRuleStatus.VALIDATED:
                return next_ == PrimaryCellRunRuleStatus.PUBLISHED
            case PrimaryCellRunRuleStatus.PUBLISHED:
                match next_:
                    case PrimaryCellRunRuleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCellRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cell run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(self.ratio + self.sample_rate, 2)

    def copy(self) -> PrimaryCellRunRule:
        return PrimaryCellRunRule(
            code=self.code,
            label=self.label,
            category=self.category,
            ratio=self.ratio,
            region=self.region,
            sample_rate=self.sample_rate,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_cell_run_rule(code: str, label: str) -> PrimaryCellRunRule:
    """Starts a primary cell run rule in status created."""
    return PrimaryCellRunRule(
        code=code,
        label=label,
        category="",
        ratio=0.0,
        region="",
        sample_rate=0.0,
        margin=0.0,
        status=PrimaryCellRunRuleStatus.CREATED,
    )


class PrimaryCellRunRuleRule(Protocol):
    """A rule a primary cell run rule must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCellRunRule) -> list[str]: ...


@dataclass
class PrimaryCellRunRuleRequiredCategoryRule:
    message: str

    def check(self, item: PrimaryCellRunRule) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCellRunRuleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCellRunRule) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCellRunRuleCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryCellRunRule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCellRunRuleAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: PrimaryCellRunRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is inconsistent"]
        return []


@dataclass
class PrimaryCellRunRuleValidator:
    """Runs every rule of a primary cell run rule."""

    rules: list[PrimaryCellRunRuleRule]

    def validate(self, item: PrimaryCellRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCellRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCellRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cell_run_rule_validator() -> PrimaryCellRunRuleValidator:
    return PrimaryCellRunRuleValidator(
        rules=[PrimaryCellRunRuleRequiredCategoryRule(message="primary cell run rule needs an entry"), PrimaryCellRunRuleSampleRateRangeRule(min=8.2, max=371.6), PrimaryCellRunRuleCategoryLengthRule(max_length=64), PrimaryCellRunRuleAllowedCategoryRule(allowed=["weighted", "manual", "global"])],
    )


class PrimaryCellRunRuleAdjuster(Protocol):
    """One step of the primary cell run rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCellRunRule, value: float) -> float: ...


@dataclass
class PrimaryCellRunRuleMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: PrimaryCellRunRule, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class MinimumPrimaryCellRunRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryCellRunRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryCellRunRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCellRunRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryCellRunRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCellRunRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryCellRunRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryCellRunRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimaryCellRunRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCellRunRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryCellRunRuleEngine:
    """Runs the primary cell run rule steps in order and keeps a trace of each."""

    steps: list[PrimaryCellRunRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryCellRunRule) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[PrimaryCellRunRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_cell_run_rule_engine() -> PrimaryCellRunRuleEngine:
    return PrimaryCellRunRuleEngine(
        steps=[PrimaryCellRunRuleMarginOffsetAdjuster(weight=1.77), MinimumPrimaryCellRunRuleAdjuster(minimum=40.3), TieredPrimaryCellRunRuleAdjuster(bounds=[366.0, 421.0, 2228.0], rates=[1.06, 0.84, 0.95]), PercentPrimaryCellRunRuleAdjuster(percent=18.5), RoundingPrimaryCellRunRuleAdjuster(step=0.5), CapPrimaryCellRunRuleAdjuster(cap=43636.0)],
        trace=[],
        floor=0.2,
        ceiling=77437.0,
    )


@dataclass
class PrimaryCellRunRuleReport:
    """Totals of primary cell run rules by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_primary_cell_run_rule_report(
    title: str,
    items: list[PrimaryCellRunRule],
    clock: Clock,
) -> PrimaryCellRunRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryCellRunRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_cell_run_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_cell_run_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def primary_cell_run_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_cell_run_claims_for_rule(items: list[CellRunClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_primary_cell_run_rules_from_claim(items: list[CellRunClaim]) -> list[PrimaryCellRunRule]:
    out: list[PrimaryCellRunRule] = []
    for item in items:
        derived = new_primary_cell_run_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_primary_cell_run_rule(item: PrimaryCellRunRule) -> str:
    return cell_run_checkpoint_bucket(item.weighted_total())


def summarize_export_slots_for_rule(items: list[ExportSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_primary_cell_run_rules_from_slot(items: list[ExportSlot]) -> list[PrimaryCellRunRule]:
    out: list[PrimaryCellRunRule] = []
    for item in items:
        derived = new_primary_cell_run_rule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_primary_cell_run_rule(item: PrimaryCellRunRule) -> float:
    return strict_export_quota_weight(2, True)
