"""Strict notebook rules: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictNotebookRuleStatus(StrEnum):
    """Where a strict notebook rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictNotebookRule:
    """A strict notebook rule. Its code is unique within a tenant."""

    code: str
    title: str
    active: bool
    segment: str
    source: str
    attributes: dict[str, str]
    pinned: bool
    attempts: int
    cost: float
    maximum: float
    notes: str
    status: StrictNotebookRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictNotebookRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictNotebookRuleStatus) -> bool:
        match self.status:
            case StrictNotebookRuleStatus.PROPOSED:
                return next_ == StrictNotebookRuleStatus.REJECTED
            case StrictNotebookRuleStatus.APPROVED:
                return next_ == StrictNotebookRuleStatus.REJECTED or next_ == StrictNotebookRuleStatus.WITHDRAWN
            case StrictNotebookRuleStatus.REJECTED:
                match next_:
                    case StrictNotebookRuleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictNotebookRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict notebook rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(float(self.attempts) - self.cost, 2)

    def copy(self) -> StrictNotebookRule:
        return StrictNotebookRule(
            code=self.code,
            title=self.title,
            active=self.active,
            segment=self.segment,
            source=self.source,
            attributes=self.attributes,
            pinned=self.pinned,
            attempts=self.attempts,
            cost=self.cost,
            maximum=self.maximum,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_notebook_rule(code: str, title: str) -> StrictNotebookRule:
    """Starts a strict notebook rule in status proposed."""
    return StrictNotebookRule(
        code=code,
        title=title,
        active=False,
        segment="",
        source="",
        attributes={},
        pinned=False,
        attempts=0,
        cost=0.0,
        maximum=0.0,
        notes="",
        status=StrictNotebookRuleStatus.PROPOSED,
    )


class StrictNotebookRuleRule(Protocol):
    """A rule a strict notebook rule must pass. Check returns its problems, or none."""

    def check(self, item: StrictNotebookRule) -> list[str]: ...


@dataclass
class StrictNotebookRuleTitleLengthRule:
    max_length: int

    def check(self, item: StrictNotebookRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictNotebookRuleSegmentLengthRule:
    max_length: int

    def check(self, item: StrictNotebookRule) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictNotebookRuleRequiredCodeRule:
    message: str

    def check(self, item: StrictNotebookRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookRuleValidator:
    """Runs every rule of a strict notebook rule."""

    rules: list[StrictNotebookRuleRule]

    def validate(self, item: StrictNotebookRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictNotebookRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictNotebookRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_notebook_rule_validator() -> StrictNotebookRuleValidator:
    return StrictNotebookRuleValidator(
        rules=[StrictNotebookRuleTitleLengthRule(max_length=32), StrictNotebookRuleSegmentLengthRule(max_length=3600), StrictNotebookRuleRequiredCodeRule(message="strict notebook rule needs a value")],
    )


class StrictNotebookRuleStep(Protocol):
    """One step of the strict notebook rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictNotebookRule, value: float) -> float: ...


@dataclass
class FlaggedStrictNotebookRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictNotebookRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictNotebookRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictNotebookRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictNotebookRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictNotebookRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictNotebookRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictNotebookRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictNotebookRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictNotebookRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentStrictNotebookRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: StrictNotebookRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictNotebookRuleEngine:
    """Runs the strict notebook rule steps in order and keeps a trace of each."""

    steps: list[StrictNotebookRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictNotebookRule) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[StrictNotebookRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_notebook_rule_engine(flags: Registry) -> StrictNotebookRuleEngine:
    return StrictNotebookRuleEngine(
        steps=[FlaggedStrictNotebookRuleAdjuster(flags=flags, flag="strict-notebook-rule-weighted", percent=-8.1), TieredStrictNotebookRuleAdjuster(bounds=[1041.0, 2365.0, 4588.0, 8549.0], rates=[0.85, 0.93, 0.89, 1.04]), MinimumStrictNotebookRuleAdjuster(minimum=38.9), PercentStrictNotebookRuleAdjuster(percent=-19.2), CapStrictNotebookRuleAdjuster(cap=32033.0), SegmentStrictNotebookRuleAdjuster(factors={"west": 1.34, "central": 1.31, "north": 1.18})],
        trace=[],
        floor=2.5,
        ceiling=23422.7,
    )


@dataclass
class StrictNotebookRuleReport:
    """Totals of strict notebook rules by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_strict_notebook_rule_report(
    title: str,
    items: list[StrictNotebookRule],
    clock: Clock,
) -> StrictNotebookRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return StrictNotebookRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_strict_notebook_rule(score: float) -> str:
    """Names the band a strict notebook rule score falls in."""
    if score < 41.2:
        return "ok"
    if score < 74.1:
        return "critical"
    return "minimal"


def merge_strict_notebook_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_notebook_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
