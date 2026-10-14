"""Partition plan rules: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_agreement.scheduled_schema_agreement import (
    ScheduledSchemaAgreement,
    classify_scheduled_schema_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanRuleStatus(StrEnum):
    """Where a partition plan rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PartitionPlanRule:
    """One partition plan rule, with what the planners need to act on it."""

    code: str
    label: str
    sequence: int
    cost: float
    notes: str
    status: PartitionPlanRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanRuleStatus) -> bool:
        match self.status:
            case PartitionPlanRuleStatus.PLANNED:
                match next_:
                    case PartitionPlanRuleStatus.SCHEDULED | PartitionPlanRuleStatus.COMPLETED:
                        return True
                return False
            case PartitionPlanRuleStatus.SCHEDULED:
                return next_ == PartitionPlanRuleStatus.CANCELLED
            case PartitionPlanRuleStatus.IN_PROGRESS:
                return next_ == PartitionPlanRuleStatus.CANCELLED
            case PartitionPlanRuleStatus.COMPLETED:
                match next_:
                    case PartitionPlanRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(self.cost - float(self.sequence), 2)

    def copy(self) -> PartitionPlanRule:
        return PartitionPlanRule(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            cost=self.cost,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_partition_plan_rule(code: str, label: str) -> PartitionPlanRule:
    """Starts a partition plan rule in status planned."""
    return PartitionPlanRule(
        code=code,
        label=label,
        sequence=0,
        cost=0.0,
        notes="",
        status=PartitionPlanRuleStatus.PLANNED,
    )


class PartitionPlanRuleRule(Protocol):
    """A rule a partition plan rule must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanRule) -> list[str]: ...


@dataclass
class PartitionPlanRuleSequenceRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanRule) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanRuleAllowedNotesRule:
    allowed: list[str]

    def check(self, item: PartitionPlanRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is unknown"]
        return []


@dataclass
class PartitionPlanRuleCostRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanRule) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanRuleRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanRuleValidator:
    """Runs every rule of a partition plan rule."""

    rules: list[PartitionPlanRuleRule]

    def validate(self, item: PartitionPlanRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_rule_validator() -> PartitionPlanRuleValidator:
    return PartitionPlanRuleValidator(
        rules=[PartitionPlanRuleSequenceRangeRule(min=32, max=32), PartitionPlanRuleAllowedNotesRule(allowed=["batched", "capped", "scheduled"]), PartitionPlanRuleCostRangeRule(min=0.5, max=2420.0), PartitionPlanRuleRequiredCodeRule(message="partition plan rule needs a value")],
    )


class PartitionPlanRuleFactor(Protocol):
    """One step of the partition plan rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanRule, value: float) -> float: ...


@dataclass
class TieredPartitionPlanRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPartitionPlanRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPartitionPlanRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanRuleEngine:
    """Runs the partition plan rule steps in order and keeps a trace of each."""

    steps: list[PartitionPlanRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PartitionPlanRule) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[PartitionPlanRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_partition_plan_rule_engine() -> PartitionPlanRuleEngine:
    return PartitionPlanRuleEngine(
        steps=[TieredPartitionPlanRuleAdjuster(bounds=[5607.0, 7223.0], rates=[1.08, 0.92]), MinimumPartitionPlanRuleAdjuster(minimum=36.6), PercentPartitionPlanRuleAdjuster(percent=-4.2)],
        trace=[],
        floor=1.0,
        ceiling=78239.5,
    )


@dataclass
class PartitionPlanRuleView:
    """How screens and exports show a partition plan rule."""

    code: str
    label_text: str
    sequence: str
    cost: str
    notes_text: str
    status_label: str


def to_partition_plan_rule_view(item: PartitionPlanRule) -> PartitionPlanRuleView:
    return PartitionPlanRuleView(
        code=item.code,
        label_text=truncate(item.label, 120),
        sequence=str(item.sequence),
        cost=format(item.cost, ".2f"),
        notes_text=truncate(item.notes, 120),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_rule_views(items: list[PartitionPlanRule]) -> list[PartitionPlanRuleView]:
    views: list[PartitionPlanRuleView] = []
    for item in items:
        views.append(to_partition_plan_rule_view(item))
    return views


def sum_partition_plan_rule_view(view: PartitionPlanRuleView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_cost = float(view.cost)
    return float(parsed_sequence) + parsed_cost


@dataclass
class PartitionPlanRuleReport:
    """Totals of partition plan rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_partition_plan_rule_report(
    title: str,
    items: list[PartitionPlanRule],
    clock: Clock,
) -> PartitionPlanRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_partition_plan_rule_code(code: str) -> str:
    """Puts a partition plan rule code in its canonical PPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPR-"):
        return clean
    return f"PPR-{clean.replace(' ', '-')}"


def classify_partition_plan_rule(score: float) -> str:
    """Names the band a partition plan rule score falls in."""
    if score < 18.2:
        return "low"
    if score < 52.5:
        return "minimal"
    return "medium"


def partition_plan_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78127.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78127.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_schema_agreements_for_rule(items: list[ScheduledSchemaAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_partition_plan_rules_from_agreement(items: list[ScheduledSchemaAgreement]) -> list[PartitionPlanRule]:
    out: list[PartitionPlanRule] = []
    for item in items:
        derived = new_partition_plan_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_partition_plan_rule(item: PartitionPlanRule) -> str:
    return classify_scheduled_schema_agreement(item.adjusted_volume())
