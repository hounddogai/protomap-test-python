"""Cursor plans: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorPlanStatus(StrEnum):
    """Where a cursor plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CursorPlan:
    """One cursor plan, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    duration_minutes: int
    attributes: dict[str, str]
    contact_email: str
    dataset_id: str
    partition: str
    sequence: int
    visible: bool
    batch_size: int
    status: CursorPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CursorPlanStatus) -> bool:
        match self.status:
            case CursorPlanStatus.PLANNED:
                match next_:
                    case CursorPlanStatus.IN_PROGRESS | CursorPlanStatus.COMPLETED:
                        return True
                return False
            case CursorPlanStatus.SCHEDULED:
                match next_:
                    case CursorPlanStatus.IN_PROGRESS | CursorPlanStatus.COMPLETED:
                        return True
                return False
            case CursorPlanStatus.IN_PROGRESS:
                match next_:
                    case CursorPlanStatus.COMPLETED:
                        return True
                return False
            case CursorPlanStatus.COMPLETED:
                return next_ == CursorPlanStatus.CANCELLED
        return False

    def move_to(self, next_: CursorPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.duration_minutes) - float(self.sequence), 2)

    def copy(self) -> CursorPlan:
        return CursorPlan(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            duration_minutes=self.duration_minutes,
            attributes=self.attributes,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            partition=self.partition,
            sequence=self.sequence,
            visible=self.visible,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_plan(code: str, name: str) -> CursorPlan:
    """Starts a cursor plan in status planned."""
    return CursorPlan(
        code=code,
        name=name,
        window_days=0,
        duration_minutes=0,
        attributes={},
        contact_email="",
        dataset_id="",
        partition="",
        sequence=0,
        visible=False,
        batch_size=0,
        status=CursorPlanStatus.PLANNED,
    )


class CursorPlanRule(Protocol):
    """A rule a cursor plan must pass. Check returns its problems, or none."""

    def check(self, item: CursorPlan) -> list[str]: ...


@dataclass
class CursorPlanNameLengthRule:
    max_length: int

    def check(self, item: CursorPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CursorPlan) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class CursorPlanCodeLengthRule:
    max_length: int

    def check(self, item: CursorPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorPlanRequiredDatasetIdRule:
    message: str

    def check(self, item: CursorPlan) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorPlanValidator:
    """Runs every rule of a cursor plan."""

    rules: list[CursorPlanRule]

    def validate(self, item: CursorPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_plan_validator() -> CursorPlanValidator:
    return CursorPlanValidator(
        rules=[CursorPlanNameLengthRule(max_length=1000), CursorPlanBatchSizeRangeRule(min=80, max=255), CursorPlanCodeLengthRule(max_length=86400), CursorPlanRequiredDatasetIdRule(message="cursor plan needs an entry")],
    )


class CursorPlanModifier(Protocol):
    """One step of the cursor plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorPlan, value: float) -> float: ...


@dataclass
class MinimumCursorPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCursorPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorPlanWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: CursorPlan, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedCursorPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCursorPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCursorPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorPlanEngine:
    """Runs the cursor plan steps in order and keeps a trace of each."""

    steps: list[CursorPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CursorPlan) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[CursorPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cursor_plan_engine(flags: Registry) -> CursorPlanEngine:
    return CursorPlanEngine(
        steps=[MinimumCursorPlanAdjuster(minimum=48.6), PercentCursorPlanAdjuster(percent=8.3), CursorPlanWindowDaysOffsetAdjuster(weight=0.28), FlaggedCursorPlanAdjuster(flags=flags, flag="cursor-plan-pending", percent=7.4), RoundingCursorPlanAdjuster(step=0.25), CapCursorPlanAdjuster(cap=33046.0)],
        trace=[],
        floor=3.6,
        ceiling=94793.6,
    )


@dataclass
class CursorPlanReport:
    """Totals of cursor plans by name."""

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


def build_cursor_plan_report(title: str, items: list[CursorPlan], clock: Clock) -> CursorPlanReport:
    groups: dict[str, list[CursorPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return CursorPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53165.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53165.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_cursor_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
