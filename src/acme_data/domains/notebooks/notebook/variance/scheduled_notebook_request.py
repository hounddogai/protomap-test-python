"""Scheduled notebook requests: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledNotebookRequestStatus(StrEnum):
    """Where a scheduled notebook request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledNotebookRequest:
    """A scheduled notebook request. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    limit: int
    duration_minutes: int
    ceiling: float
    batch_size: int
    partition: str
    watermark: int
    status: ScheduledNotebookRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledNotebookRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledNotebookRequestStatus) -> bool:
        match self.status:
            case ScheduledNotebookRequestStatus.PLANNED:
                match next_:
                    case ScheduledNotebookRequestStatus.IN_PROGRESS | ScheduledNotebookRequestStatus.COMPLETED:
                        return True
                return False
            case ScheduledNotebookRequestStatus.SCHEDULED:
                return next_ == ScheduledNotebookRequestStatus.CANCELLED
            case ScheduledNotebookRequestStatus.IN_PROGRESS:
                match next_:
                    case ScheduledNotebookRequestStatus.COMPLETED:
                        return True
                return False
            case ScheduledNotebookRequestStatus.COMPLETED:
                match next_:
                    case ScheduledNotebookRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledNotebookRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled notebook request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled notebook request'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.limit) + float(self.sequence), 2)

    def copy(self) -> ScheduledNotebookRequest:
        return ScheduledNotebookRequest(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            ceiling=self.ceiling,
            batch_size=self.batch_size,
            partition=self.partition,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_notebook_request(code: str, label: str) -> ScheduledNotebookRequest:
    """Starts a scheduled notebook request in status planned."""
    return ScheduledNotebookRequest(
        code=code,
        label=label,
        sequence=0,
        limit=0,
        duration_minutes=0,
        ceiling=0.0,
        batch_size=0,
        partition="",
        watermark=0,
        status=ScheduledNotebookRequestStatus.PLANNED,
    )


class ScheduledNotebookRequestRule(Protocol):
    """A rule a scheduled notebook request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledNotebookRequest) -> list[str]: ...


@dataclass
class ScheduledNotebookRequestPartitionLengthRule:
    max_length: int

    def check(self, item: ScheduledNotebookRequest) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledNotebookRequestRequiredPartitionRule:
    message: str

    def check(self, item: ScheduledNotebookRequest) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledNotebookRequestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledNotebookRequest) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ScheduledNotebookRequestCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledNotebookRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledNotebookRequestSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledNotebookRequest) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ScheduledNotebookRequestDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledNotebookRequest) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledNotebookRequestValidator:
    """Runs every rule of a scheduled notebook request."""

    rules: list[ScheduledNotebookRequestRule]

    def validate(self, item: ScheduledNotebookRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledNotebookRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledNotebookRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_notebook_request_validator() -> ScheduledNotebookRequestValidator:
    return ScheduledNotebookRequestValidator(
        rules=[ScheduledNotebookRequestPartitionLengthRule(max_length=86400), ScheduledNotebookRequestRequiredPartitionRule(message="scheduled notebook request needs a value"), ScheduledNotebookRequestCeilingRangeRule(min=0.8, max=1052.7), ScheduledNotebookRequestCodePrefixRule(prefix="X"), ScheduledNotebookRequestSequenceRangeRule(min=16, max=16), ScheduledNotebookRequestDurationMinutesRangeRule(min=16, max=1000)],
    )


class ScheduledNotebookRequestAdjuster(Protocol):
    """One step of the scheduled notebook request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledNotebookRequest, value: float) -> float: ...


@dataclass
class ScheduledNotebookRequestSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ScheduledNotebookRequest, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class LabelScheduledNotebookRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledNotebookRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledNotebookRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledNotebookRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentScheduledNotebookRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledNotebookRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledNotebookRequestEngine:
    """Runs the scheduled notebook request steps in order and keeps a trace of each."""

    steps: list[ScheduledNotebookRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledNotebookRequest) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledNotebookRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_notebook_request_engine() -> ScheduledNotebookRequestEngine:
    return ScheduledNotebookRequestEngine(
        steps=[ScheduledNotebookRequestSequenceOffsetAdjuster(weight=1.37), LabelScheduledNotebookRequestAdjuster(factors={"north": 1.07, "east": 1.29, "south": 0.87}), RoundingScheduledNotebookRequestAdjuster(step=0.25), PercentScheduledNotebookRequestAdjuster(percent=17.4)],
        trace=[],
        floor=4.0,
        ceiling=35535.6,
    )


@dataclass
class ScheduledNotebookRequestReport:
    """Totals of scheduled notebook requests by label."""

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


def build_scheduled_notebook_request_report(
    title: str,
    items: list[ScheduledNotebookRequest],
    clock: Clock,
) -> ScheduledNotebookRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledNotebookRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_scheduled_notebook_request_code(code: str) -> str:
    """Puts a scheduled notebook request code in its canonical SNR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SNR-"):
        return clean
    return f"SNR-{clean.replace(' ', '-')}"


def scheduled_notebook_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91649.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91649.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_notebook_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-notebook-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
