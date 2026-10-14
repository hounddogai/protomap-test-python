"""Notebook overrides: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookOverrideStatus(StrEnum):
    """Where a notebook override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookOverride:
    """A notebook override. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    ceiling: float
    ratio: float
    capacity: int
    attempts: int
    external_ref: str
    status: NotebookOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookOverrideStatus) -> bool:
        match self.status:
            case NotebookOverrideStatus.PROPOSED:
                return next_ == NotebookOverrideStatus.REJECTED or next_ == NotebookOverrideStatus.WITHDRAWN
            case NotebookOverrideStatus.APPROVED:
                return next_ == NotebookOverrideStatus.REJECTED
            case NotebookOverrideStatus.REJECTED:
                match next_:
                    case NotebookOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.capacity) + float(self.version), 2)

    def copy(self) -> NotebookOverride:
        return NotebookOverride(
            code=self.code,
            name=self.name,
            version=self.version,
            ceiling=self.ceiling,
            ratio=self.ratio,
            capacity=self.capacity,
            attempts=self.attempts,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_override(code: str, name: str) -> NotebookOverride:
    """Starts a notebook override in status proposed."""
    return NotebookOverride(
        code=code,
        name=name,
        version=0,
        ceiling=0.0,
        ratio=0.0,
        capacity=0,
        attempts=0,
        external_ref="",
        status=NotebookOverrideStatus.PROPOSED,
    )


class NotebookOverrideRule(Protocol):
    """A rule a notebook override must pass. Check returns its problems, or none."""

    def check(self, item: NotebookOverride) -> list[str]: ...


@dataclass
class NotebookOverrideRequiredCodeRule:
    message: str

    def check(self, item: NotebookOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookOverrideRequiredExternalRefRule:
    message: str

    def check(self, item: NotebookOverride) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookOverrideRequiredNameRule:
    message: str

    def check(self, item: NotebookOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookOverrideExternalRefLengthRule:
    max_length: int

    def check(self, item: NotebookOverride) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookOverrideValidator:
    """Runs every rule of a notebook override."""

    rules: list[NotebookOverrideRule]

    def validate(self, item: NotebookOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_override_validator() -> NotebookOverrideValidator:
    return NotebookOverrideValidator(
        rules=[NotebookOverrideRequiredCodeRule(message="notebook override needs this field"), NotebookOverrideRequiredExternalRefRule(message="notebook override needs an entry"), NotebookOverrideRequiredNameRule(message="notebook override needs this field"), NotebookOverrideExternalRefLengthRule(max_length=16)],
    )


class NotebookOverrideFactor(Protocol):
    """One step of the notebook override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookOverride, value: float) -> float: ...


@dataclass
class MinimumNotebookOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedNotebookOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingNotebookOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NotebookOverrideEngine:
    """Runs the notebook override steps in order and keeps a trace of each."""

    steps: list[NotebookOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: NotebookOverride) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_notebook_override_engine(flags: Registry) -> NotebookOverrideEngine:
    return NotebookOverrideEngine(
        steps=[MinimumNotebookOverrideAdjuster(minimum=26.0), FlaggedNotebookOverrideAdjuster(flags=flags, flag="notebook-override-regional", percent=-8.5), RoundingNotebookOverrideAdjuster(step=0.5)],
        trace=[],
        floor=2.1,
        ceiling=30721.9,
    )


@dataclass
class NotebookOverrideView:
    """How screens and exports show a notebook override."""

    code: str
    name_text: str
    version: str
    ceiling: str
    ratio_text: str
    capacity: str
    attempts: str
    external_ref: str
    status_label: str


def to_notebook_override_view(item: NotebookOverride) -> NotebookOverrideView:
    return NotebookOverrideView(
        code=item.code,
        name_text=item.name,
        version=str(item.version),
        ceiling=format(item.ceiling, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        capacity=str(item.capacity),
        attempts=str(item.attempts),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_notebook_override_views(items: list[NotebookOverride]) -> list[NotebookOverrideView]:
    views: list[NotebookOverrideView] = []
    for item in items:
        views.append(to_notebook_override_view(item))
    return views


def sum_notebook_override_view(view: NotebookOverrideView) -> float:
    parsed_version = int(view.version)
    parsed_ceiling = float(view.ceiling)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_version) + parsed_ceiling + parsed_ratio


@dataclass
class NotebookOverrideReport:
    """Totals of notebook overrides by name."""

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


def build_notebook_override_report(
    title: str,
    items: list[NotebookOverride],
    clock: Clock,
) -> NotebookOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return NotebookOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def notebook_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def notebook_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78784.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78784.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_notebook_override(score: float) -> str:
    """Names the band a notebook override score falls in."""
    if score < 9.8:
        return "critical"
    if score < 11.8:
        return "medium"
    if score < 12.2:
        return "ok"
    if score < 33.4:
        return "watch"
    return "low"
