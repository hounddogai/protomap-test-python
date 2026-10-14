"""Lenient audit plans: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.rule.global_purpose_segment import (
    GlobalPurposeSegment,
    classify_global_purpose_segment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientAuditPlanStatus(StrEnum):
    """Where a lenient audit plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientAuditPlan:
    """One lenient audit plan, with what the planners need to act on it."""

    code: str
    name: str
    grace_days: int
    checksum: str
    timezone: str
    ceiling: float
    status: LenientAuditPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAuditPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientAuditPlanStatus) -> bool:
        match self.status:
            case LenientAuditPlanStatus.CREATED:
                return next_ == LenientAuditPlanStatus.VALIDATED or next_ == LenientAuditPlanStatus.PUBLISHED
            case LenientAuditPlanStatus.VALIDATED:
                match next_:
                    case LenientAuditPlanStatus.PUBLISHED:
                        return True
                return False
            case LenientAuditPlanStatus.PUBLISHED:
                match next_:
                    case LenientAuditPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAuditPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient audit plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(float(self.grace_days) * self.ceiling, 2)

    def copy(self) -> LenientAuditPlan:
        return LenientAuditPlan(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            checksum=self.checksum,
            timezone=self.timezone,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_audit_plan(code: str, name: str) -> LenientAuditPlan:
    """Starts a lenient audit plan in status created."""
    return LenientAuditPlan(
        code=code,
        name=name,
        grace_days=0,
        checksum="",
        timezone="",
        ceiling=0.0,
        status=LenientAuditPlanStatus.CREATED,
    )


class LenientAuditPlanRule(Protocol):
    """A rule a lenient audit plan must pass. Check returns its problems, or none."""

    def check(self, item: LenientAuditPlan) -> list[str]: ...


@dataclass
class LenientAuditPlanAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: LenientAuditPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is stale"]
        return []


@dataclass
class LenientAuditPlanRequiredCodeRule:
    message: str

    def check(self, item: LenientAuditPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAuditPlanRequiredChecksumRule:
    message: str

    def check(self, item: LenientAuditPlan) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAuditPlanRequiredNameRule:
    message: str

    def check(self, item: LenientAuditPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAuditPlanValidator:
    """Runs every rule of a lenient audit plan."""

    rules: list[LenientAuditPlanRule]

    def validate(self, item: LenientAuditPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientAuditPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAuditPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_audit_plan_validator() -> LenientAuditPlanValidator:
    return LenientAuditPlanValidator(
        rules=[LenientAuditPlanAllowedTimezoneRule(allowed=["manual", "weighted"]), LenientAuditPlanRequiredCodeRule(message="lenient audit plan needs an entry"), LenientAuditPlanRequiredChecksumRule(message="lenient audit plan needs an entry"), LenientAuditPlanRequiredNameRule(message="lenient audit plan needs an entry")],
    )


class LenientAuditPlanModifier(Protocol):
    """One step of the lenient audit plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAuditPlan, value: float) -> float: ...


@dataclass
class RoundingLenientAuditPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientAuditPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameLenientAuditPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientAuditPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLenientAuditPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientAuditPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientAuditPlanCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: LenientAuditPlan, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class LenientAuditPlanEngine:
    """Runs the lenient audit plan steps in order and keeps a trace of each."""

    steps: list[LenientAuditPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientAuditPlan) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[LenientAuditPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_audit_plan_engine() -> LenientAuditPlanEngine:
    return LenientAuditPlanEngine(
        steps=[RoundingLenientAuditPlanAdjuster(step=0.05), NameLenientAuditPlanAdjuster(factors={"north": 0.88, "east": 1.27, "west": 1.31}), TieredLenientAuditPlanAdjuster(bounds=[1594.0, 3512.0, 6115.0, 8344.0], rates=[0.89, 1.13, 0.93, 1.01]), LenientAuditPlanCeilingOffsetAdjuster(weight=1.68)],
        trace=[],
        floor=1.5,
        ceiling=50614.0,
    )


@dataclass
class LenientAuditPlanReport:
    """Totals of lenient audit plans by name."""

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


def build_lenient_audit_plan_report(
    title: str,
    items: list[LenientAuditPlan],
    clock: Clock,
) -> LenientAuditPlanReport:
    groups: dict[str, list[LenientAuditPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientAuditPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return LenientAuditPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_audit_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_lenient_audit_plan_code(code: str) -> str:
    """Puts a lenient audit plan code in its canonical LAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LAP-"):
        return clean
    return f"LAP-{clean.replace(' ', '-')}"


def summarize_global_purpose_segments_for_plan(items: list[GlobalPurposeSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_lenient_audit_plans_from_segment(items: list[GlobalPurposeSegment]) -> list[LenientAuditPlan]:
    out: list[LenientAuditPlan] = []
    for item in items:
        derived = new_lenient_audit_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_lenient_audit_plan(item: LenientAuditPlan) -> str:
    return classify_global_purpose_segment(item.weighted_load())
