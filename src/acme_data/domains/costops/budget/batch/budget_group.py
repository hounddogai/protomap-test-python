"""Budget groups: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.item.budget_entry import BudgetEntry
from acme_data.domains.costops.budget.item.default_budget_item import normalize_default_budget_item_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetGroupStatus(StrEnum):
    """Where a budget group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BudgetGroup:
    """The record of a budget group and its current status."""

    code: str
    name: str
    locale: str
    contact_email: str
    schema_version: int
    segment: str
    status: BudgetGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BudgetGroupStatus) -> bool:
        match self.status:
            case BudgetGroupStatus.NEW:
                match next_:
                    case BudgetGroupStatus.RUNNING | BudgetGroupStatus.FAILED:
                        return True
                return False
            case BudgetGroupStatus.QUEUED:
                return next_ == BudgetGroupStatus.DONE or next_ == BudgetGroupStatus.FAILED
            case BudgetGroupStatus.RUNNING:
                match next_:
                    case BudgetGroupStatus.DONE:
                        return True
                return False
            case BudgetGroupStatus.DONE:
                return next_ == BudgetGroupStatus.FAILED
        return False

    def move_to(self, next_: BudgetGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> BudgetGroup:
        return BudgetGroup(
            code=self.code,
            name=self.name,
            locale=self.locale,
            contact_email=self.contact_email,
            schema_version=self.schema_version,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_budget_group(code: str, name: str) -> BudgetGroup:
    """Starts a budget group in status new."""
    return BudgetGroup(
        code=code,
        name=name,
        locale="",
        contact_email="",
        schema_version=0,
        segment="",
        status=BudgetGroupStatus.NEW,
    )


class BudgetGroupRule(Protocol):
    """A rule a budget group must pass. Check returns its problems, or none."""

    def check(self, item: BudgetGroup) -> list[str]: ...


@dataclass
class BudgetGroupSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: BudgetGroup) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class BudgetGroupLocaleLengthRule:
    max_length: int

    def check(self, item: BudgetGroup) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetGroupCodePrefixRule:
    prefix: str

    def check(self, item: BudgetGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetGroupNameLengthRule:
    max_length: int

    def check(self, item: BudgetGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetGroupContactEmailLengthRule:
    max_length: int

    def check(self, item: BudgetGroup) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetGroupValidator:
    """Runs every rule of a budget group."""

    rules: list[BudgetGroupRule]

    def validate(self, item: BudgetGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_group_validator() -> BudgetGroupValidator:
    return BudgetGroupValidator(
        rules=[BudgetGroupSchemaVersionRangeRule(min=16, max=120), BudgetGroupLocaleLengthRule(max_length=120), BudgetGroupCodePrefixRule(prefix="ACM"), BudgetGroupNameLengthRule(max_length=80), BudgetGroupContactEmailLengthRule(max_length=80)],
    )


class BudgetGroupAdjuster(Protocol):
    """One step of the budget group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetGroup, value: float) -> float: ...


@dataclass
class RoundingBudgetGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBudgetGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBudgetGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BudgetGroupEngine:
    """Runs the budget group steps in order and keeps a trace of each."""

    steps: list[BudgetGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetGroup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[BudgetGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_group_engine(flags: Registry) -> BudgetGroupEngine:
    return BudgetGroupEngine(
        steps=[RoundingBudgetGroupAdjuster(step=1.0), FlaggedBudgetGroupAdjuster(flags=flags, flag="budget-group-regional", percent=5.1), MinimumBudgetGroupAdjuster(minimum=43.8)],
        trace=[],
        floor=3.6,
        ceiling=31769.2,
    )


@dataclass
class BudgetGroupView:
    """How screens and exports show a budget group."""

    code_text: str
    name_text: str
    locale: str
    contact_email: str
    schema_version: str
    segment: str
    status_label: str


def to_budget_group_view(item: BudgetGroup) -> BudgetGroupView:
    return BudgetGroupView(
        code_text=item.code,
        name_text=truncate(item.name, 80),
        locale=truncate(item.locale, 64),
        contact_email=truncate(item.contact_email, 64),
        schema_version=str(item.schema_version),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_budget_group_views(items: list[BudgetGroup]) -> list[BudgetGroupView]:
    views: list[BudgetGroupView] = []
    for item in items:
        views.append(to_budget_group_view(item))
    return views


def sum_budget_group_view(view: BudgetGroupView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class BudgetGroupReport:
    """Totals of budget groups by locale."""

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


def build_budget_group_report(title: str, items: list[BudgetGroup], clock: Clock) -> BudgetGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BudgetGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_budget_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_budget_group(score: float) -> str:
    """Names the band a budget group score falls in."""
    if score < 3.3:
        return "medium"
    if score < 9.1:
        return "elevated"
    return "ok"


def budget_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_budget_entries_for_group(items: list[BudgetEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_budget_groups_from_entry(items: list[BudgetEntry]) -> list[BudgetGroup]:
    out: list[BudgetGroup] = []
    for item in items:
        derived = new_budget_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_budget_group(item: BudgetGroup) -> str:
    return normalize_default_budget_item_code(item.code)
