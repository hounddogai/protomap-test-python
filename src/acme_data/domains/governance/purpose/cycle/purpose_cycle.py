"""Purpose cycles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeCycleStatus(StrEnum):
    """Where a purpose cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PurposeCycle:
    """A purpose cycle as the purpose team keeps it."""

    code: str
    title: str
    pinned: bool
    margin: float
    starts_at: int
    timezone: str
    drift: float
    status: PurposeCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PurposeCycleStatus) -> bool:
        match self.status:
            case PurposeCycleStatus.PROPOSED:
                match next_:
                    case PurposeCycleStatus.WITHDRAWN:
                        return True
                return False
            case PurposeCycleStatus.APPROVED:
                match next_:
                    case PurposeCycleStatus.WITHDRAWN:
                        return True
                return False
            case PurposeCycleStatus.REJECTED:
                return next_ == PurposeCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: PurposeCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'purpose cycle'} {self.code}"

    def net_load(self) -> float:
        return round(self.drift - float(self.starts_at), 2)

    def copy(self) -> PurposeCycle:
        return PurposeCycle(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            margin=self.margin,
            starts_at=self.starts_at,
            timezone=self.timezone,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_cycle(code: str, title: str) -> PurposeCycle:
    """Starts a purpose cycle in status proposed."""
    return PurposeCycle(
        code=code,
        title=title,
        pinned=False,
        margin=0.0,
        starts_at=0,
        timezone="",
        drift=0.0,
        status=PurposeCycleStatus.PROPOSED,
    )


class PurposeCycleRule(Protocol):
    """A rule a purpose cycle must pass. Check returns its problems, or none."""

    def check(self, item: PurposeCycle) -> list[str]: ...


@dataclass
class PurposeCycleCodeLengthRule:
    max_length: int

    def check(self, item: PurposeCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeCyclePinnedGuardRule:
    limit: float

    def check(self, item: PurposeCycle) -> list[str]:
        if item.pinned and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PurposeCycleTimezoneLengthRule:
    max_length: int

    def check(self, item: PurposeCycle) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeCycleMarginRangeRule:
    min: float
    max: float

    def check(self, item: PurposeCycle) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class PurposeCycleValidator:
    """Runs every rule of a purpose cycle."""

    rules: list[PurposeCycleRule]

    def validate(self, item: PurposeCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_cycle_validator() -> PurposeCycleValidator:
    return PurposeCycleValidator(
        rules=[PurposeCycleCodeLengthRule(max_length=86400), PurposeCyclePinnedGuardRule(limit=2.7), PurposeCycleTimezoneLengthRule(max_length=120), PurposeCycleMarginRangeRule(min=7.3, max=3682.3)],
    )


class PurposeCycleAdjuster(Protocol):
    """One step of the purpose cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeCycle, value: float) -> float: ...


@dataclass
class RoundingPurposeCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPurposeCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPurposeCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeCycleEngine:
    """Runs the purpose cycle steps in order and keeps a trace of each."""

    steps: list[PurposeCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PurposeCycle) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_purpose_cycle_engine(flags: Registry) -> PurposeCycleEngine:
    return PurposeCycleEngine(
        steps=[RoundingPurposeCycleAdjuster(step=0.1), CapPurposeCycleAdjuster(cap=1556.0), FlaggedPurposeCycleAdjuster(flags=flags, flag="purpose-cycle-regional", percent=-3.8)],
        trace=[],
        floor=2.3,
        ceiling=48436.4,
    )


@dataclass
class PurposeCycleView:
    """How screens and exports show a purpose cycle."""

    code: str
    title: str
    pinned_text: str
    margin: str
    starts_at: str
    timezone_text: str
    drift: str
    status_label: str


def to_purpose_cycle_view(item: PurposeCycle) -> PurposeCycleView:
    return PurposeCycleView(
        code=item.code,
        title=item.title,
        pinned_text=f"{item.pinned}",
        margin=format(item.margin, ".2f"),
        starts_at=str(item.starts_at),
        timezone_text=item.timezone,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_cycle_views(items: list[PurposeCycle]) -> list[PurposeCycleView]:
    views: list[PurposeCycleView] = []
    for item in items:
        views.append(to_purpose_cycle_view(item))
    return views


def sum_purpose_cycle_view(view: PurposeCycleView) -> float:
    parsed_margin = float(view.margin)
    parsed_starts_at = int(view.starts_at)
    parsed_drift = float(view.drift)
    return parsed_margin + float(parsed_starts_at) + parsed_drift


@dataclass
class PurposeCycleReport:
    """Totals of purpose cycles by title."""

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


def build_purpose_cycle_report(title: str, items: list[PurposeCycle], clock: Clock) -> PurposeCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return PurposeCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def purpose_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33808.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33808.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_purpose_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_purpose_cycle_code(code: str) -> str:
    """Puts a purpose cycle code in its canonical PC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PC-"):
        return clean
    return f"PC-{clean.replace(' ', '-')}"
