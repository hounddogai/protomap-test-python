"""View groups: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewGroupStatus(StrEnum):
    """Where a view group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewGroup:
    """A view group as the view team keeps it."""

    code: str
    name: str
    cost: float
    quantity: int
    revision: int
    score: float
    rate: float
    phone: str
    sequence: int
    region: str
    null_ratio: float
    status: ViewGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewGroupStatus) -> bool:
        match self.status:
            case ViewGroupStatus.PROPOSED:
                return next_ == ViewGroupStatus.APPROVED or next_ == ViewGroupStatus.WITHDRAWN
            case ViewGroupStatus.APPROVED:
                match next_:
                    case ViewGroupStatus.REJECTED | ViewGroupStatus.WITHDRAWN:
                        return True
                return False
            case ViewGroupStatus.REJECTED:
                match next_:
                    case ViewGroupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ViewGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(self.null_ratio + self.rate, 2)

    def copy(self) -> ViewGroup:
        return ViewGroup(
            code=self.code,
            name=self.name,
            cost=self.cost,
            quantity=self.quantity,
            revision=self.revision,
            score=self.score,
            rate=self.rate,
            phone=self.phone,
            sequence=self.sequence,
            region=self.region,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_view_group(code: str, name: str) -> ViewGroup:
    """Starts a view group in status proposed."""
    return ViewGroup(
        code=code,
        name=name,
        cost=0.0,
        quantity=0,
        revision=0,
        score=0.0,
        rate=0.0,
        phone="",
        sequence=0,
        region="",
        null_ratio=0.0,
        status=ViewGroupStatus.PROPOSED,
    )


class ViewGroupRule(Protocol):
    """A rule a view group must pass. Check returns its problems, or none."""

    def check(self, item: ViewGroup) -> list[str]: ...


@dataclass
class ViewGroupCodeLengthRule:
    max_length: int

    def check(self, item: ViewGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewGroupRequiredRegionRule:
    message: str

    def check(self, item: ViewGroup) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewGroupNameLengthRule:
    max_length: int

    def check(self, item: ViewGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewGroupPhoneLengthRule:
    max_length: int

    def check(self, item: ViewGroup) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewGroupScoreRangeRule:
    min: float
    max: float

    def check(self, item: ViewGroup) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewGroupValidator:
    """Runs every rule of a view group."""

    rules: list[ViewGroupRule]

    def validate(self, item: ViewGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_group_validator() -> ViewGroupValidator:
    return ViewGroupValidator(
        rules=[ViewGroupCodeLengthRule(max_length=1000), ViewGroupRequiredRegionRule(message="view group needs this field"), ViewGroupNameLengthRule(max_length=3600), ViewGroupPhoneLengthRule(max_length=255), ViewGroupScoreRangeRule(min=2.0, max=4441.3)],
    )


class ViewGroupModifier(Protocol):
    """One step of the view group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewGroup, value: float) -> float: ...


@dataclass
class MinimumViewGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionViewGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ViewGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingViewGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapViewGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedViewGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ViewGroupEngine:
    """Runs the view group steps in order and keeps a trace of each."""

    steps: list[ViewGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ViewGroup) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ViewGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_view_group_engine(flags: Registry) -> ViewGroupEngine:
    return ViewGroupEngine(
        steps=[MinimumViewGroupAdjuster(minimum=14.0), RegionViewGroupAdjuster(factors={"online": 0.98, "east": 1.29}), RoundingViewGroupAdjuster(step=0.1), CapViewGroupAdjuster(cap=10761.0), FlaggedViewGroupAdjuster(flags=flags, flag="view-group-manual", percent=5.0)],
        trace=[],
        floor=0.6,
        ceiling=35941.3,
    )


@dataclass
class ViewGroupReport:
    """Totals of view groups by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_view_group_report(title: str, items: list[ViewGroup], clock: Clock) -> ViewGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ViewGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84519.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84519.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_view_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_view_group(score: float) -> str:
    """Names the band a view group score falls in."""
    if score < 9.0:
        return "ok"
    if score < 47.8:
        return "medium"
    if score < 88.9:
        return "minimal"
    return "critical"
