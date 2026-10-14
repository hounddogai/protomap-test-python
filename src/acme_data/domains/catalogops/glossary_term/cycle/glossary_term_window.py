"""Glossary term windows: the record, its validation rules, calculation, reports, and policies."""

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


class GlossaryTermWindowStatus(StrEnum):
    """Where a glossary term window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlossaryTermWindow:
    """A glossary term window as the glossary term team keeps it."""

    code: str
    title: str
    partition: str
    maximum: float
    channel: str
    batch_size: int
    sequence: int
    owner_id: str
    status: GlossaryTermWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermWindowStatus) -> bool:
        match self.status:
            case GlossaryTermWindowStatus.IDLE:
                match next_:
                    case GlossaryTermWindowStatus.STOPPED:
                        return True
                return False
            case GlossaryTermWindowStatus.WARMING:
                match next_:
                    case GlossaryTermWindowStatus.STOPPED:
                        return True
                return False
            case GlossaryTermWindowStatus.READY:
                return next_ == GlossaryTermWindowStatus.STOPPED
            case GlossaryTermWindowStatus.DRAINING:
                match next_:
                    case GlossaryTermWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'glossary term window'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.batch_size) * self.maximum, 2)

    def copy(self) -> GlossaryTermWindow:
        return GlossaryTermWindow(
            code=self.code,
            title=self.title,
            partition=self.partition,
            maximum=self.maximum,
            channel=self.channel,
            batch_size=self.batch_size,
            sequence=self.sequence,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_glossary_term_window(code: str, title: str) -> GlossaryTermWindow:
    """Starts a glossary term window in status idle."""
    return GlossaryTermWindow(
        code=code,
        title=title,
        partition="",
        maximum=0.0,
        channel="",
        batch_size=0,
        sequence=0,
        owner_id="",
        status=GlossaryTermWindowStatus.IDLE,
    )


class GlossaryTermWindowRule(Protocol):
    """A rule a glossary term window must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermWindow) -> list[str]: ...


@dataclass
class GlossaryTermWindowMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermWindow) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermWindowPartitionLengthRule:
    max_length: int

    def check(self, item: GlossaryTermWindow) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermWindowCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermWindowValidator:
    """Runs every rule of a glossary term window."""

    rules: list[GlossaryTermWindowRule]

    def validate(self, item: GlossaryTermWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_window_validator() -> GlossaryTermWindowValidator:
    return GlossaryTermWindowValidator(
        rules=[GlossaryTermWindowMaximumRangeRule(min=3.9, max=2851.4), GlossaryTermWindowPartitionLengthRule(max_length=64), GlossaryTermWindowCodeLengthRule(max_length=120)],
    )


class GlossaryTermWindowModifier(Protocol):
    """One step of the glossary term window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermWindow, value: float) -> float: ...


@dataclass
class MinimumGlossaryTermWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlossaryTermWindowBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: GlossaryTermWindow, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class FlaggedGlossaryTermWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlossaryTermWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlossaryTermWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlossaryTermWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlossaryTermWindowEngine:
    """Runs the glossary term window steps in order and keeps a trace of each."""

    steps: list[GlossaryTermWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlossaryTermWindow) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[GlossaryTermWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_glossary_term_window_engine(flags: Registry) -> GlossaryTermWindowEngine:
    return GlossaryTermWindowEngine(
        steps=[MinimumGlossaryTermWindowAdjuster(minimum=26.5), GlossaryTermWindowBatchSizeOffsetAdjuster(weight=1.18), FlaggedGlossaryTermWindowAdjuster(flags=flags, flag="glossary-term-window-manual", percent=6.5), PercentGlossaryTermWindowAdjuster(percent=-24.3), RoundingGlossaryTermWindowAdjuster(step=0.5), CapGlossaryTermWindowAdjuster(cap=1563.0)],
        trace=[],
        floor=4.0,
        ceiling=94174.8,
    )


@dataclass
class GlossaryTermWindowReport:
    """Totals of glossary term windows by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_glossary_term_window_report(
    title: str,
    items: list[GlossaryTermWindow],
    clock: Clock,
) -> GlossaryTermWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def glossary_term_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def glossary_term_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87814.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87814.0:
            break
        spent += amount
        accepted += 1
    return accepted
