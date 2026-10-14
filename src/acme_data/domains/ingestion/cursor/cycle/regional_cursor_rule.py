"""Regional cursor rules: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCursorRuleStatus(StrEnum):
    """Where a regional cursor rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalCursorRule:
    """A regional cursor rule as the cursor team keeps it."""

    code: str
    label: str
    maximum: float
    retries: int
    margin: float
    null_ratio: float
    approved: bool
    ceiling: float
    phone: str
    status: RegionalCursorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCursorRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalCursorRuleStatus) -> bool:
        match self.status:
            case RegionalCursorRuleStatus.NEW:
                return next_ == RegionalCursorRuleStatus.RUNNING or next_ == RegionalCursorRuleStatus.FAILED
            case RegionalCursorRuleStatus.QUEUED:
                return next_ == RegionalCursorRuleStatus.RUNNING
            case RegionalCursorRuleStatus.RUNNING:
                return next_ == RegionalCursorRuleStatus.DONE or next_ == RegionalCursorRuleStatus.FAILED
            case RegionalCursorRuleStatus.DONE:
                return next_ == RegionalCursorRuleStatus.FAILED
        return False

    def move_to(self, next_: RegionalCursorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cursor rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional cursor rule'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.maximum - float(self.retries), 2)

    def copy(self) -> RegionalCursorRule:
        return RegionalCursorRule(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            retries=self.retries,
            margin=self.margin,
            null_ratio=self.null_ratio,
            approved=self.approved,
            ceiling=self.ceiling,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_cursor_rule(code: str, label: str) -> RegionalCursorRule:
    """Starts a regional cursor rule in status new."""
    return RegionalCursorRule(
        code=code,
        label=label,
        maximum=0.0,
        retries=0,
        margin=0.0,
        null_ratio=0.0,
        approved=False,
        ceiling=0.0,
        phone="",
        status=RegionalCursorRuleStatus.NEW,
    )


class RegionalCursorRuleRule(Protocol):
    """A rule a regional cursor rule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCursorRule) -> list[str]: ...


@dataclass
class RegionalCursorRuleRequiredLabelRule:
    message: str

    def check(self, item: RegionalCursorRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCursorRuleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCursorRule) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCursorRuleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCursorRule) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class RegionalCursorRuleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCursorRule) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RegionalCursorRuleRequiredCodeRule:
    message: str

    def check(self, item: RegionalCursorRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCursorRuleValidator:
    """Runs every rule of a regional cursor rule."""

    rules: list[RegionalCursorRuleRule]

    def validate(self, item: RegionalCursorRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCursorRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCursorRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cursor_rule_validator() -> RegionalCursorRuleValidator:
    return RegionalCursorRuleValidator(
        rules=[RegionalCursorRuleRequiredLabelRule(message="regional cursor rule needs an entry"), RegionalCursorRuleRetriesRangeRule(min=32, max=64), RegionalCursorRuleNullRatioRangeRule(min=1.7, max=1353.3), RegionalCursorRuleMaximumRangeRule(min=8.1, max=2324.0), RegionalCursorRuleRequiredCodeRule(message="regional cursor rule needs a value")],
    )


class RegionalCursorRuleStep(Protocol):
    """One step of the regional cursor rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCursorRule, value: float) -> float: ...


@dataclass
class RegionalCursorRuleRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RegionalCursorRule, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class LabelRegionalCursorRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalCursorRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalCursorRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCursorRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCursorRuleEngine:
    """Runs the regional cursor rule steps in order and keeps a trace of each."""

    steps: list[RegionalCursorRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalCursorRule) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[RegionalCursorRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_cursor_rule_engine(flags: Registry) -> RegionalCursorRuleEngine:
    return RegionalCursorRuleEngine(
        steps=[RegionalCursorRuleRetriesOffsetAdjuster(weight=0.49), LabelRegionalCursorRuleAdjuster(factors={"south": 1.28, "central": 1.13, "east": 1.02}), FlaggedRegionalCursorRuleAdjuster(flags=flags, flag="regional-cursor-rule-regional", percent=9.0)],
        trace=[],
        floor=0.6,
        ceiling=29397.0,
    )


@dataclass
class RegionalCursorRuleReport:
    """Totals of regional cursor rules by label."""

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


def build_regional_cursor_rule_report(
    title: str,
    items: list[RegionalCursorRule],
    clock: Clock,
) -> RegionalCursorRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalCursorRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_cursor_rule_code(code: str) -> str:
    """Puts a regional cursor rule code in its canonical RCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCR-"):
        return clean
    return f"RCR-{clean.replace(' ', '-')}"


def regional_cursor_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_cursor_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
