"""Regional deployment baselines: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalDeploymentBaselineStatus(StrEnum):
    """Where a regional deployment baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalDeploymentBaseline:
    """A regional deployment baseline. Its code is unique within a tenant."""

    code: str
    label: str
    floor_value: float
    freshness_hours: int
    revision: int
    unit: str
    sample_rate: float
    status: RegionalDeploymentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDeploymentBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalDeploymentBaselineStatus) -> bool:
        match self.status:
            case RegionalDeploymentBaselineStatus.CREATED:
                return next_ == RegionalDeploymentBaselineStatus.RETIRED
            case RegionalDeploymentBaselineStatus.VALIDATED:
                match next_:
                    case RegionalDeploymentBaselineStatus.RETIRED:
                        return True
                return False
            case RegionalDeploymentBaselineStatus.PUBLISHED:
                match next_:
                    case RegionalDeploymentBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDeploymentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional deployment baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(self.floor_value * float(self.revision), 2)

    def copy(self) -> RegionalDeploymentBaseline:
        return RegionalDeploymentBaseline(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            freshness_hours=self.freshness_hours,
            revision=self.revision,
            unit=self.unit,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_deployment_baseline(code: str, label: str) -> RegionalDeploymentBaseline:
    """Starts a regional deployment baseline in status created."""
    return RegionalDeploymentBaseline(
        code=code,
        label=label,
        floor_value=0.0,
        freshness_hours=0,
        revision=0,
        unit="",
        sample_rate=0.0,
        status=RegionalDeploymentBaselineStatus.CREATED,
    )


class RegionalDeploymentBaselineRule(Protocol):
    """A rule a regional deployment baseline must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDeploymentBaseline) -> list[str]: ...


@dataclass
class RegionalDeploymentBaselineRequiredUnitRule:
    message: str

    def check(self, item: RegionalDeploymentBaseline) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDeploymentBaselineRequiredLabelRule:
    message: str

    def check(self, item: RegionalDeploymentBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDeploymentBaselineRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalDeploymentBaseline) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class RegionalDeploymentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: RegionalDeploymentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalDeploymentBaselineFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RegionalDeploymentBaseline) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class RegionalDeploymentBaselineFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RegionalDeploymentBaseline) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class RegionalDeploymentBaselineValidator:
    """Runs every rule of a regional deployment baseline."""

    rules: list[RegionalDeploymentBaselineRule]

    def validate(self, item: RegionalDeploymentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalDeploymentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDeploymentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_deployment_baseline_validator() -> RegionalDeploymentBaselineValidator:
    return RegionalDeploymentBaselineValidator(
        rules=[RegionalDeploymentBaselineRequiredUnitRule(message="regional deployment baseline needs this field"), RegionalDeploymentBaselineRequiredLabelRule(message="regional deployment baseline needs this field"), RegionalDeploymentBaselineRevisionRangeRule(min=255, max=3600), RegionalDeploymentBaselineCodePrefixRule(prefix="Q"), RegionalDeploymentBaselineFreshnessHoursRangeRule(min=32, max=3600), RegionalDeploymentBaselineFloorValueRangeRule(min=1.2, max=3898.2)],
    )


class RegionalDeploymentBaselineStep(Protocol):
    """One step of the regional deployment baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalDeploymentBaseline, value: float) -> float: ...


@dataclass
class MinimumRegionalDeploymentBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalDeploymentBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitRegionalDeploymentBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RegionalDeploymentBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalDeploymentBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalDeploymentBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalDeploymentBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalDeploymentBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalDeploymentBaselineEngine:
    """Runs the regional deployment baseline steps in order and keeps a trace of each."""

    steps: list[RegionalDeploymentBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalDeploymentBaseline) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[RegionalDeploymentBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_deployment_baseline_engine() -> RegionalDeploymentBaselineEngine:
    return RegionalDeploymentBaselineEngine(
        steps=[MinimumRegionalDeploymentBaselineAdjuster(minimum=0.8), UnitRegionalDeploymentBaselineAdjuster(factors={"west": 1.38}), PercentRegionalDeploymentBaselineAdjuster(percent=1.0), TieredRegionalDeploymentBaselineAdjuster(bounds=[237.0, 6619.0], rates=[0.91, 1.04])],
        trace=[],
        floor=4.7,
        ceiling=35887.8,
    )


@dataclass
class RegionalDeploymentBaselineView:
    """How screens and exports show a regional deployment baseline."""

    code: str
    label_text: str
    floor_value: str
    freshness_hours_text: str
    revision: str
    unit: str
    sample_rate_text: str
    status_label: str


def to_regional_deployment_baseline_view(item: RegionalDeploymentBaseline) -> RegionalDeploymentBaselineView:
    return RegionalDeploymentBaselineView(
        code=truncate(item.code, 40),
        label_text=truncate(item.label, 40),
        floor_value=format(item.floor_value, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        revision=str(item.revision),
        unit=item.unit,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_deployment_baseline_views(
    items: list[RegionalDeploymentBaseline],
) -> list[RegionalDeploymentBaselineView]:
    views: list[RegionalDeploymentBaselineView] = []
    for item in items:
        views.append(to_regional_deployment_baseline_view(item))
    return views


def sum_regional_deployment_baseline_view(view: RegionalDeploymentBaselineView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_revision = int(view.revision)
    return parsed_floor_value + float(parsed_freshness_hours) + float(parsed_revision)


@dataclass
class RegionalDeploymentBaselineReport:
    """Totals of regional deployment baselines by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_regional_deployment_baseline_report(
    title: str,
    items: list[RegionalDeploymentBaseline],
    clock: Clock,
) -> RegionalDeploymentBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalDeploymentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_deployment_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51997.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51997.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_deployment_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-deployment-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_deployment_baseline_code(code: str) -> str:
    """Puts a regional deployment baseline code in its canonical RDB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDB-"):
        return clean
    return f"RDB-{clean.replace(' ', '-')}"


def regional_deployment_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
