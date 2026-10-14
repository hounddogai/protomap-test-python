"""Seasonal notebook bundles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalNotebookBundleStatus(StrEnum):
    """Where a seasonal notebook bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalNotebookBundle:
    """A seasonal notebook bundle as the notebook team keeps it."""

    code: str
    name: str
    active: bool
    cost: float
    ceiling: float
    status: SeasonalNotebookBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalNotebookBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalNotebookBundleStatus) -> bool:
        match self.status:
            case SeasonalNotebookBundleStatus.OPEN:
                match next_:
                    case SeasonalNotebookBundleStatus.RESOLVED | SeasonalNotebookBundleStatus.REOPENED:
                        return True
                return False
            case SeasonalNotebookBundleStatus.IN_REVIEW:
                return next_ == SeasonalNotebookBundleStatus.REOPENED
            case SeasonalNotebookBundleStatus.RESOLVED:
                return next_ == SeasonalNotebookBundleStatus.REOPENED or next_ == SeasonalNotebookBundleStatus.ARCHIVED
            case SeasonalNotebookBundleStatus.REOPENED:
                return next_ == SeasonalNotebookBundleStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalNotebookBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal notebook bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(self.ceiling * self.cost, 2)

    def copy(self) -> SeasonalNotebookBundle:
        return SeasonalNotebookBundle(
            code=self.code,
            name=self.name,
            active=self.active,
            cost=self.cost,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_notebook_bundle(code: str, name: str) -> SeasonalNotebookBundle:
    """Starts a seasonal notebook bundle in status open."""
    return SeasonalNotebookBundle(
        code=code,
        name=name,
        active=False,
        cost=0.0,
        ceiling=0.0,
        status=SeasonalNotebookBundleStatus.OPEN,
    )


class SeasonalNotebookBundleRule(Protocol):
    """A rule a seasonal notebook bundle must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalNotebookBundle) -> list[str]: ...


@dataclass
class SeasonalNotebookBundleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalNotebookBundle) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalNotebookBundleRequiredCodeRule:
    message: str

    def check(self, item: SeasonalNotebookBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalNotebookBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalNotebookBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class SeasonalNotebookBundleActiveGuardRule:
    limit: float

    def check(self, item: SeasonalNotebookBundle) -> list[str]:
        if item.active and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalNotebookBundleCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalNotebookBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalNotebookBundleValidator:
    """Runs every rule of a seasonal notebook bundle."""

    rules: list[SeasonalNotebookBundleRule]

    def validate(self, item: SeasonalNotebookBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalNotebookBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalNotebookBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_notebook_bundle_validator() -> SeasonalNotebookBundleValidator:
    return SeasonalNotebookBundleValidator(
        rules=[SeasonalNotebookBundleCeilingRangeRule(min=6.5, max=2985.0), SeasonalNotebookBundleRequiredCodeRule(message="seasonal notebook bundle needs this field"), SeasonalNotebookBundleAllowedCodeRule(allowed=["global", "regional", "seasonal"]), SeasonalNotebookBundleActiveGuardRule(limit=9.6), SeasonalNotebookBundleCodePrefixRule(prefix="X")],
    )


class SeasonalNotebookBundleAdjuster(Protocol):
    """One step of the seasonal notebook bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalNotebookBundle, value: float) -> float: ...


@dataclass
class SeasonalNotebookBundleCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: SeasonalNotebookBundle, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class MinimumSeasonalNotebookBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalNotebookBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameSeasonalNotebookBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalNotebookBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalNotebookBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalNotebookBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalNotebookBundleEngine:
    """Runs the seasonal notebook bundle steps in order and keeps a trace of each."""

    steps: list[SeasonalNotebookBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalNotebookBundle) -> float:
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

    def evaluate_all(self, items: list[SeasonalNotebookBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_notebook_bundle_engine() -> SeasonalNotebookBundleEngine:
    return SeasonalNotebookBundleEngine(
        steps=[SeasonalNotebookBundleCostOffsetAdjuster(weight=0.41), MinimumSeasonalNotebookBundleAdjuster(minimum=4.2), NameSeasonalNotebookBundleAdjuster(factors={"north": 1.13}), TieredSeasonalNotebookBundleAdjuster(bounds=[149.0, 896.0, 3573.0, 6946.0], rates=[0.81, 1.1, 0.95, 1.07])],
        trace=[],
        floor=3.5,
        ceiling=43823.1,
    )


@dataclass
class SeasonalNotebookBundleReport:
    """Totals of seasonal notebook bundles by name."""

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


def build_seasonal_notebook_bundle_report(
    title: str,
    items: list[SeasonalNotebookBundle],
    clock: Clock,
) -> SeasonalNotebookBundleReport:
    groups: dict[str, list[SeasonalNotebookBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalNotebookBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return SeasonalNotebookBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_notebook_bundle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_seasonal_notebook_bundle_code(code: str) -> str:
    """Puts a seasonal notebook bundle code in its canonical SNB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SNB-"):
        return clean
    return f"SNB-{clean.replace(' ', '-')}"


def classify_seasonal_notebook_bundle(score: float) -> str:
    """Names the band a seasonal notebook bundle score falls in."""
    if score < 41.4:
        return "high"
    if score < 45.0:
        return "medium"
    if score < 67.4:
        return "critical"
    if score < 67.6:
        return "watch"
    return "low"


def seasonal_notebook_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28338.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28338.0:
            break
        spent += amount
        accepted += 1
    return accepted
