"""Lenient rule set windows: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientRuleSetWindowStatus(StrEnum):
    """Where a lenient rule set window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientRuleSetWindow:
    """A lenient rule set window. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    drift: float
    partition: str
    dataset_id: str
    row_count: int
    weight: float
    contact_email: str
    status: LenientRuleSetWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRuleSetWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientRuleSetWindowStatus) -> bool:
        match self.status:
            case LenientRuleSetWindowStatus.NEW:
                return next_ == LenientRuleSetWindowStatus.DONE
            case LenientRuleSetWindowStatus.QUEUED:
                return next_ == LenientRuleSetWindowStatus.RUNNING or next_ == LenientRuleSetWindowStatus.DONE
            case LenientRuleSetWindowStatus.RUNNING:
                match next_:
                    case LenientRuleSetWindowStatus.DONE:
                        return True
                return False
            case LenientRuleSetWindowStatus.DONE:
                return next_ == LenientRuleSetWindowStatus.FAILED
        return False

    def move_to(self, next_: LenientRuleSetWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rule set window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_volume(self) -> float:
        return round(float(self.row_count) + self.drift, 2)

    def copy(self) -> LenientRuleSetWindow:
        return LenientRuleSetWindow(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            drift=self.drift,
            partition=self.partition,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            weight=self.weight,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_rule_set_window(code: str, title: str) -> LenientRuleSetWindow:
    """Starts a lenient rule set window in status new."""
    return LenientRuleSetWindow(
        code=code,
        title=title,
        attempts=0,
        drift=0.0,
        partition="",
        dataset_id="",
        row_count=0,
        weight=0.0,
        contact_email="",
        status=LenientRuleSetWindowStatus.NEW,
    )


class LenientRuleSetWindowRule(Protocol):
    """A rule a lenient rule set window must pass. Check returns its problems, or none."""

    def check(self, item: LenientRuleSetWindow) -> list[str]: ...


@dataclass
class LenientRuleSetWindowRequiredPartitionRule:
    message: str

    def check(self, item: LenientRuleSetWindow) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetWindowRequiredDatasetIdRule:
    message: str

    def check(self, item: LenientRuleSetWindow) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetWindowCodeLengthRule:
    max_length: int

    def check(self, item: LenientRuleSetWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRuleSetWindowCodePrefixRule:
    prefix: str

    def check(self, item: LenientRuleSetWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientRuleSetWindowValidator:
    """Runs every rule of a lenient rule set window."""

    rules: list[LenientRuleSetWindowRule]

    def validate(self, item: LenientRuleSetWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRuleSetWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRuleSetWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rule_set_window_validator() -> LenientRuleSetWindowValidator:
    return LenientRuleSetWindowValidator(
        rules=[LenientRuleSetWindowRequiredPartitionRule(message="lenient rule set window needs this field"), LenientRuleSetWindowRequiredDatasetIdRule(message="lenient rule set window needs an entry"), LenientRuleSetWindowCodeLengthRule(max_length=64), LenientRuleSetWindowCodePrefixRule(prefix="REF")],
    )


class LenientRuleSetWindowFactor(Protocol):
    """One step of the lenient rule set window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientRuleSetWindow, value: float) -> float: ...


@dataclass
class FlaggedLenientRuleSetWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientRuleSetWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientRuleSetWindowDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: LenientRuleSetWindow, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredLenientRuleSetWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientRuleSetWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleLenientRuleSetWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientRuleSetWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientRuleSetWindowEngine:
    """Runs the lenient rule set window steps in order and keeps a trace of each."""

    steps: list[LenientRuleSetWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientRuleSetWindow) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientRuleSetWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_rule_set_window_engine(flags: Registry) -> LenientRuleSetWindowEngine:
    return LenientRuleSetWindowEngine(
        steps=[FlaggedLenientRuleSetWindowAdjuster(flags=flags, flag="lenient-rule-set-window-manual", percent=-7.0), LenientRuleSetWindowDriftOffsetAdjuster(weight=1.64), TieredLenientRuleSetWindowAdjuster(bounds=[21.0, 1538.0, 3217.0, 4988.0], rates=[0.98, 1.1, 0.83, 0.89]), TitleLenientRuleSetWindowAdjuster(factors={"central": 1.37, "west": 0.87, "east": 1.05})],
        trace=[],
        floor=0.8,
        ceiling=40888.8,
    )


@dataclass
class LenientRuleSetWindowView:
    """How screens and exports show a lenient rule set window."""

    code_text: str
    title_text: str
    attempts: str
    drift: str
    partition: str
    dataset_id: str
    row_count: str
    weight: str
    contact_email: str
    status_label: str


def to_lenient_rule_set_window_view(item: LenientRuleSetWindow) -> LenientRuleSetWindowView:
    return LenientRuleSetWindowView(
        code_text=item.code,
        title_text=item.title,
        attempts=str(item.attempts),
        drift=format(item.drift, ".2f"),
        partition=truncate(item.partition, 80),
        dataset_id=truncate(item.dataset_id, 80),
        row_count=str(item.row_count),
        weight=format(item.weight, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_rule_set_window_views(items: list[LenientRuleSetWindow]) -> list[LenientRuleSetWindowView]:
    views: list[LenientRuleSetWindowView] = []
    for item in items:
        views.append(to_lenient_rule_set_window_view(item))
    return views


def sum_lenient_rule_set_window_view(view: LenientRuleSetWindowView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_drift = float(view.drift)
    parsed_row_count = int(view.row_count)
    return float(parsed_attempts) + parsed_drift + float(parsed_row_count)


@dataclass
class LenientRuleSetWindowReport:
    """Totals of lenient rule set windows by title."""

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


def build_lenient_rule_set_window_report(
    title: str,
    items: list[LenientRuleSetWindow],
    clock: Clock,
) -> LenientRuleSetWindowReport:
    groups: dict[str, list[LenientRuleSetWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientRuleSetWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return LenientRuleSetWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_lenient_rule_set_window_code(code: str) -> str:
    """Puts a lenient rule set window code in its canonical LRSW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRSW-"):
        return clean
    return f"LRSW-{clean.replace(' ', '-')}"


def lenient_rule_set_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def lenient_rule_set_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99047.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99047.0:
            break
        spent += amount
        accepted += 1
    return accepted
