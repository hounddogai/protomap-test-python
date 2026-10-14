"""Throttle budgets: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ThrottleBudgetStatus(StrEnum):
    """Where a throttle budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ThrottleBudget:
    """The record of a throttle budget and its current status."""

    code: str
    title: str
    grace_days: int
    schema_version: int
    version: int
    status: ThrottleBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ThrottleBudgetStatus) -> bool:
        match self.status:
            case ThrottleBudgetStatus.NEW:
                match next_:
                    case ThrottleBudgetStatus.QUEUED:
                        return True
                return False
            case ThrottleBudgetStatus.QUEUED:
                match next_:
                    case ThrottleBudgetStatus.RUNNING | ThrottleBudgetStatus.DONE:
                        return True
                return False
            case ThrottleBudgetStatus.RUNNING:
                return next_ == ThrottleBudgetStatus.DONE or next_ == ThrottleBudgetStatus.FAILED
            case ThrottleBudgetStatus.DONE:
                match next_:
                    case ThrottleBudgetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(float(self.version) * float(self.grace_days), 2)

    def copy(self) -> ThrottleBudget:
        return ThrottleBudget(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            schema_version=self.schema_version,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_throttle_budget(code: str, title: str) -> ThrottleBudget:
    """Starts a throttle budget in status new."""
    return ThrottleBudget(
        code=code,
        title=title,
        grace_days=0,
        schema_version=0,
        version=0,
        status=ThrottleBudgetStatus.NEW,
    )


class ThrottleBudgetRule(Protocol):
    """A rule a throttle budget must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleBudget) -> list[str]: ...


@dataclass
class ThrottleBudgetCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleBudgetSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleBudget) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ThrottleBudgetRequiredCodeRule:
    message: str

    def check(self, item: ThrottleBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ThrottleBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ThrottleBudgetCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleBudgetTitleLengthRule:
    max_length: int

    def check(self, item: ThrottleBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleBudgetValidator:
    """Runs every rule of a throttle budget."""

    rules: list[ThrottleBudgetRule]

    def validate(self, item: ThrottleBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_budget_validator() -> ThrottleBudgetValidator:
    return ThrottleBudgetValidator(
        rules=[ThrottleBudgetCodeLengthRule(max_length=86400), ThrottleBudgetSchemaVersionRangeRule(min=120, max=1000), ThrottleBudgetRequiredCodeRule(message="throttle budget needs an entry"), ThrottleBudgetAllowedCodeRule(allowed=["weighted", "default", "fallback"]), ThrottleBudgetCodePrefixRule(prefix="ACM"), ThrottleBudgetTitleLengthRule(max_length=16)],
    )


class ThrottleBudgetModifier(Protocol):
    """One step of the throttle budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleBudget, value: float) -> float: ...


@dataclass
class MinimumThrottleBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapThrottleBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedThrottleBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleThrottleBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ThrottleBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottleBudgetVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ThrottleBudget, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class ThrottleBudgetEngine:
    """Runs the throttle budget steps in order and keeps a trace of each."""

    steps: list[ThrottleBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ThrottleBudget) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ThrottleBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_throttle_budget_engine(flags: Registry) -> ThrottleBudgetEngine:
    return ThrottleBudgetEngine(
        steps=[MinimumThrottleBudgetAdjuster(minimum=33.7), CapThrottleBudgetAdjuster(cap=47601.0), FlaggedThrottleBudgetAdjuster(flags=flags, flag="throttle-budget-fallback", percent=5.6), TitleThrottleBudgetAdjuster(factors={"retail": 1.05}), ThrottleBudgetVersionOffsetAdjuster(weight=0.07)],
        trace=[],
        floor=1.9,
        ceiling=89892.0,
    )


@dataclass
class ThrottleBudgetView:
    """How screens and exports show a throttle budget."""

    code_text: str
    title: str
    grace_days: str
    schema_version: str
    version: str
    status_label: str


def to_throttle_budget_view(item: ThrottleBudget) -> ThrottleBudgetView:
    return ThrottleBudgetView(
        code_text=truncate(item.code, 40),
        title=item.title,
        grace_days=str(item.grace_days),
        schema_version=str(item.schema_version),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_budget_views(items: list[ThrottleBudget]) -> list[ThrottleBudgetView]:
    views: list[ThrottleBudgetView] = []
    for item in items:
        views.append(to_throttle_budget_view(item))
    return views


def sum_throttle_budget_view(view: ThrottleBudgetView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_schema_version = int(view.schema_version)
    parsed_version = int(view.version)
    return float(parsed_grace_days) + float(parsed_schema_version) + float(parsed_version)


@dataclass
class ThrottleBudgetReport:
    """Totals of throttle budgets by title."""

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


def build_throttle_budget_report(title: str, items: list[ThrottleBudget], clock: Clock) -> ThrottleBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ThrottleBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def throttle_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_throttle_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_throttle_budget(score: float) -> str:
    """Names the band a throttle budget score falls in."""
    if score < 6.2:
        return "critical"
    if score < 28.3:
        return "minimal"
    if score < 80.1:
        return "high"
    if score < 87.6:
        return "medium"
    return "ok"


def throttle_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88575.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88575.0:
            break
        spent += amount
        accepted += 1
    return accepted
