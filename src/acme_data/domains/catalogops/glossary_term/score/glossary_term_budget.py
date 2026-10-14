"""Glossary term budgets: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.budget.global_tag_policy_budget import GlobalTagPolicyBudget
from acme_data.domains.catalogops.tag_policy.budget.tag_policy_review import normalize_tag_policy_review_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermBudgetStatus(StrEnum):
    """Where a glossary term budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlossaryTermBudget:
    """The record of a glossary term budget and its current status."""

    code: str
    title: str
    created_at: int
    weight: float
    visible: bool
    ceiling: float
    null_ratio: float
    updated_at: int
    minimum: float
    threshold: float
    quantity: int
    status: GlossaryTermBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermBudgetStatus) -> bool:
        match self.status:
            case GlossaryTermBudgetStatus.CREATED:
                match next_:
                    case GlossaryTermBudgetStatus.VALIDATED | GlossaryTermBudgetStatus.RETIRED:
                        return True
                return False
            case GlossaryTermBudgetStatus.VALIDATED:
                return next_ == GlossaryTermBudgetStatus.PUBLISHED or next_ == GlossaryTermBudgetStatus.RETIRED
            case GlossaryTermBudgetStatus.PUBLISHED:
                match next_:
                    case GlossaryTermBudgetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(self.null_ratio * float(self.quantity), 2)

    def copy(self) -> GlossaryTermBudget:
        return GlossaryTermBudget(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            weight=self.weight,
            visible=self.visible,
            ceiling=self.ceiling,
            null_ratio=self.null_ratio,
            updated_at=self.updated_at,
            minimum=self.minimum,
            threshold=self.threshold,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_glossary_term_budget(code: str, title: str) -> GlossaryTermBudget:
    """Starts a glossary term budget in status created."""
    return GlossaryTermBudget(
        code=code,
        title=title,
        created_at=0,
        weight=0.0,
        visible=False,
        ceiling=0.0,
        null_ratio=0.0,
        updated_at=0,
        minimum=0.0,
        threshold=0.0,
        quantity=0,
        status=GlossaryTermBudgetStatus.CREATED,
    )


class GlossaryTermBudgetRule(Protocol):
    """A rule a glossary term budget must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermBudget) -> list[str]: ...


@dataclass
class GlossaryTermBudgetCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermBudgetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermBudget) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermBudgetVisibleGuardRule:
    limit: int

    def check(self, item: GlossaryTermBudget) -> list[str]:
        if item.visible and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class GlossaryTermBudgetRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermBudgetRequiredTitleRule:
    message: str

    def check(self, item: GlossaryTermBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermBudgetValidator:
    """Runs every rule of a glossary term budget."""

    rules: list[GlossaryTermBudgetRule]

    def validate(self, item: GlossaryTermBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_budget_validator() -> GlossaryTermBudgetValidator:
    return GlossaryTermBudgetValidator(
        rules=[GlossaryTermBudgetCodePrefixRule(prefix="OPS"), GlossaryTermBudgetCreatedAtRangeRule(min=16, max=1000), GlossaryTermBudgetVisibleGuardRule(limit=64), GlossaryTermBudgetRequiredCodeRule(message="glossary term budget needs this field"), GlossaryTermBudgetRequiredTitleRule(message="glossary term budget needs this field")],
    )


class GlossaryTermBudgetAdjuster(Protocol):
    """One step of the glossary term budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermBudget, value: float) -> float: ...


@dataclass
class PercentGlossaryTermBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermBudgetThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: GlossaryTermBudget, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class CapGlossaryTermBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlossaryTermBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlossaryTermBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlossaryTermBudgetEngine:
    """Runs the glossary term budget steps in order and keeps a trace of each."""

    steps: list[GlossaryTermBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlossaryTermBudget) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_glossary_term_budget_engine(flags: Registry) -> GlossaryTermBudgetEngine:
    return GlossaryTermBudgetEngine(
        steps=[PercentGlossaryTermBudgetAdjuster(percent=8.4), GlossaryTermBudgetThresholdOffsetAdjuster(weight=0.53), CapGlossaryTermBudgetAdjuster(cap=48562.0), FlaggedGlossaryTermBudgetAdjuster(flags=flags, flag="glossary-term-budget-pending", percent=-3.2), RoundingGlossaryTermBudgetAdjuster(step=0.05)],
        trace=[],
        floor=3.5,
        ceiling=12853.7,
    )


@dataclass
class GlossaryTermBudgetView:
    """How screens and exports show a glossary term budget."""

    code: str
    title: str
    created_at_text: str
    weight_text: str
    visible: str
    ceiling: str
    null_ratio: str
    updated_at: str
    minimum_text: str
    threshold: str
    quantity_text: str
    status_label: str


def to_glossary_term_budget_view(item: GlossaryTermBudget) -> GlossaryTermBudgetView:
    return GlossaryTermBudgetView(
        code=item.code,
        title=item.title,
        created_at_text=str(item.created_at),
        weight_text=format(item.weight, ".2f"),
        visible=f"{item.visible}",
        ceiling=format(item.ceiling, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        updated_at=str(item.updated_at),
        minimum_text=format(item.minimum, ".2f"),
        threshold=format(item.threshold, ".2f"),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_budget_views(items: list[GlossaryTermBudget]) -> list[GlossaryTermBudgetView]:
    views: list[GlossaryTermBudgetView] = []
    for item in items:
        views.append(to_glossary_term_budget_view(item))
    return views


def sum_glossary_term_budget_view(view: GlossaryTermBudgetView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_weight = float(view.weight_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_created_at) + parsed_weight + parsed_ceiling


@dataclass
class GlossaryTermBudgetReport:
    """Totals of glossary term budgets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_glossary_term_budget_report(
    title: str,
    items: list[GlossaryTermBudget],
    clock: Clock,
) -> GlossaryTermBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def glossary_term_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def glossary_term_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71933.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71933.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_glossary_term_budget(score: float) -> str:
    """Names the band a glossary term budget score falls in."""
    if score < 52.5:
        return "critical"
    if score < 67.7:
        return "ok"
    return "high"


def probe_glossary_term_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_tag_policy_budgets_for_budget(items: list[GlobalTagPolicyBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_glossary_term_budgets_from_budget(items: list[GlobalTagPolicyBudget]) -> list[GlossaryTermBudget]:
    out: list[GlossaryTermBudget] = []
    for item in items:
        derived = new_glossary_term_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_glossary_term_budget(item: GlossaryTermBudget) -> str:
    return normalize_tag_policy_review_code(item.code)
