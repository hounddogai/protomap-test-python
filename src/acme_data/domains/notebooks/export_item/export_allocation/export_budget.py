"""Export budgets: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportBudgetStatus(StrEnum):
    """Where a export budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExportBudget:
    """One export budget, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    country: str
    rate: float
    owner_id: str
    status: ExportBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExportBudgetStatus) -> bool:
        match self.status:
            case ExportBudgetStatus.DRAFT:
                match next_:
                    case ExportBudgetStatus.SUSPENDED:
                        return True
                return False
            case ExportBudgetStatus.PENDING:
                match next_:
                    case ExportBudgetStatus.ACTIVE | ExportBudgetStatus.SUSPENDED:
                        return True
                return False
            case ExportBudgetStatus.ACTIVE:
                match next_:
                    case ExportBudgetStatus.SUSPENDED:
                        return True
                return False
            case ExportBudgetStatus.SUSPENDED:
                return next_ == ExportBudgetStatus.CLOSED
        return False

    def move_to(self, next_: ExportBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> ExportBudget:
        return ExportBudget(
            code=self.code,
            name=self.name,
            locale=self.locale,
            country=self.country,
            rate=self.rate,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_export_budget(code: str, name: str) -> ExportBudget:
    """Starts a export budget in status draft."""
    return ExportBudget(
        code=code,
        name=name,
        locale="",
        country="",
        rate=0.0,
        owner_id="",
        status=ExportBudgetStatus.DRAFT,
    )


class ExportBudgetRule(Protocol):
    """A rule a export budget must pass. Check returns its problems, or none."""

    def check(self, item: ExportBudget) -> list[str]: ...


@dataclass
class ExportBudgetRequiredNameRule:
    message: str

    def check(self, item: ExportBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportBudgetLocaleLengthRule:
    max_length: int

    def check(self, item: ExportBudget) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportBudgetNameLengthRule:
    max_length: int

    def check(self, item: ExportBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportBudgetRateRangeRule:
    min: float
    max: float

    def check(self, item: ExportBudget) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ExportBudgetValidator:
    """Runs every rule of a export budget."""

    rules: list[ExportBudgetRule]

    def validate(self, item: ExportBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_budget_validator() -> ExportBudgetValidator:
    return ExportBudgetValidator(
        rules=[ExportBudgetRequiredNameRule(message="export budget needs this field"), ExportBudgetLocaleLengthRule(max_length=16), ExportBudgetNameLengthRule(max_length=32), ExportBudgetRateRangeRule(min=8.4, max=1863.1)],
    )


class ExportBudgetStep(Protocol):
    """One step of the export budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportBudget, value: float) -> float: ...


@dataclass
class PercentExportBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExportBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExportBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedExportBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportBudgetRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ExportBudget, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class CapExportBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportBudgetEngine:
    """Runs the export budget steps in order and keeps a trace of each."""

    steps: list[ExportBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportBudget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_budget_engine(flags: Registry) -> ExportBudgetEngine:
    return ExportBudgetEngine(
        steps=[PercentExportBudgetAdjuster(percent=-12.4), TieredExportBudgetAdjuster(bounds=[4922.0, 8390.0], rates=[0.87, 1.13]), MinimumExportBudgetAdjuster(minimum=47.8), FlaggedExportBudgetAdjuster(flags=flags, flag="export-budget-scheduled", percent=7.8), ExportBudgetRateOffsetAdjuster(weight=0.46), CapExportBudgetAdjuster(cap=10399.0)],
        trace=[],
        floor=3.9,
        ceiling=92305.6,
    )


@dataclass
class ExportBudgetView:
    """How screens and exports show a export budget."""

    code: str
    name: str
    locale_text: str
    country: str
    rate: str
    owner_id_text: str
    status_label: str


def to_export_budget_view(item: ExportBudget) -> ExportBudgetView:
    return ExportBudgetView(
        code=item.code,
        name=truncate(item.name, 120),
        locale_text=item.locale,
        country=item.country,
        rate=format(item.rate, ".2f"),
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_export_budget_views(items: list[ExportBudget]) -> list[ExportBudgetView]:
    views: list[ExportBudgetView] = []
    for item in items:
        views.append(to_export_budget_view(item))
    return views


def sum_export_budget_view(view: ExportBudgetView) -> float:
    parsed_rate = float(view.rate)
    return parsed_rate


@dataclass
class ExportBudgetReport:
    """Totals of export budgets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_export_budget_report(title: str, items: list[ExportBudget], clock: Clock) -> ExportBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ExportBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def export_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_export_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
