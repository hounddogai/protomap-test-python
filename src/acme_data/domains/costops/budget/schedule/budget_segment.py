"""Budget segments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BudgetSegmentStatus(StrEnum):
    """Where a budget segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetSegment:
    """One budget segment, with what the planners need to act on it."""

    code: str
    label: str
    duration_minutes: int
    sequence: int
    name: str
    discount: float
    sample_rate: float
    ratio: float
    grace_days: int
    phone: str
    batch_size: int
    status: BudgetSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetSegmentStatus) -> bool:
        match self.status:
            case BudgetSegmentStatus.PROPOSED:
                return next_ == BudgetSegmentStatus.WITHDRAWN
            case BudgetSegmentStatus.APPROVED:
                return next_ == BudgetSegmentStatus.REJECTED or next_ == BudgetSegmentStatus.WITHDRAWN
            case BudgetSegmentStatus.REJECTED:
                return next_ == BudgetSegmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: BudgetSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(self.sample_rate + self.discount, 2)

    def copy(self) -> BudgetSegment:
        return BudgetSegment(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            sequence=self.sequence,
            name=self.name,
            discount=self.discount,
            sample_rate=self.sample_rate,
            ratio=self.ratio,
            grace_days=self.grace_days,
            phone=self.phone,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_budget_segment(code: str, label: str) -> BudgetSegment:
    """Starts a budget segment in status proposed."""
    return BudgetSegment(
        code=code,
        label=label,
        duration_minutes=0,
        sequence=0,
        name="",
        discount=0.0,
        sample_rate=0.0,
        ratio=0.0,
        grace_days=0,
        phone="",
        batch_size=0,
        status=BudgetSegmentStatus.PROPOSED,
    )


class BudgetSegmentRule(Protocol):
    """A rule a budget segment must pass. Check returns its problems, or none."""

    def check(self, item: BudgetSegment) -> list[str]: ...


@dataclass
class BudgetSegmentRequiredNameRule:
    message: str

    def check(self, item: BudgetSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetSegmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BudgetSegment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class BudgetSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: BudgetSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class BudgetSegmentCodeLengthRule:
    max_length: int

    def check(self, item: BudgetSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetSegmentRequiredCodeRule:
    message: str

    def check(self, item: BudgetSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetSegmentValidator:
    """Runs every rule of a budget segment."""

    rules: list[BudgetSegmentRule]

    def validate(self, item: BudgetSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_segment_validator() -> BudgetSegmentValidator:
    return BudgetSegmentValidator(
        rules=[BudgetSegmentRequiredNameRule(message="budget segment needs a value"), BudgetSegmentDurationMinutesRangeRule(min=120, max=255), BudgetSegmentAllowedNameRule(allowed=["capped"]), BudgetSegmentCodeLengthRule(max_length=3600), BudgetSegmentRequiredCodeRule(message="budget segment needs an entry")],
    )


class BudgetSegmentAdjuster(Protocol):
    """One step of the budget segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetSegment, value: float) -> float: ...


@dataclass
class MinimumBudgetSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelBudgetSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BudgetSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BudgetSegmentDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: BudgetSegment, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapBudgetSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BudgetSegmentEngine:
    """Runs the budget segment steps in order and keeps a trace of each."""

    steps: list[BudgetSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetSegment) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_segment_engine() -> BudgetSegmentEngine:
    return BudgetSegmentEngine(
        steps=[MinimumBudgetSegmentAdjuster(minimum=37.9), LabelBudgetSegmentAdjuster(factors={"east": 0.96}), BudgetSegmentDurationMinutesOffsetAdjuster(weight=0.27), CapBudgetSegmentAdjuster(cap=8874.0)],
        trace=[],
        floor=1.9,
        ceiling=35701.9,
    )


@dataclass
class BudgetSegmentView:
    """How screens and exports show a budget segment."""

    code: str
    label: str
    duration_minutes: str
    sequence_text: str
    name_text: str
    discount: str
    sample_rate_text: str
    ratio: str
    grace_days_text: str
    phone_text: str
    batch_size: str
    status_label: str


def to_budget_segment_view(item: BudgetSegment) -> BudgetSegmentView:
    return BudgetSegmentView(
        code=truncate(item.code, 40),
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        sequence_text=str(item.sequence),
        name_text=truncate(item.name, 120),
        discount=format(item.discount, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        ratio=format(item.ratio, ".2f"),
        grace_days_text=str(item.grace_days),
        phone_text=truncate(item.phone, 40),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_budget_segment_views(items: list[BudgetSegment]) -> list[BudgetSegmentView]:
    views: list[BudgetSegmentView] = []
    for item in items:
        views.append(to_budget_segment_view(item))
    return views


def sum_budget_segment_view(view: BudgetSegmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_sequence = int(view.sequence_text)
    parsed_discount = float(view.discount)
    return float(parsed_duration_minutes) + float(parsed_sequence) + parsed_discount


def classify_budget_segment(score: float) -> str:
    """Names the band a budget segment score falls in."""
    if score < 12.7:
        return "minimal"
    if score < 38.6:
        return "high"
    if score < 50.0:
        return "critical"
    if score < 79.8:
        return "elevated"
    return "watch"


def probe_budget_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def budget_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def budget_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
