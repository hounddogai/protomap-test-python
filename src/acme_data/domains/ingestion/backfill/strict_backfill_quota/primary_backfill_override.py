"""Primary backfill overrides: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryBackfillOverrideStatus(StrEnum):
    """Where a primary backfill override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryBackfillOverride:
    """One primary backfill override, with what the planners need to act on it."""

    code: str
    title: str
    version: int
    approved: bool
    batch_size: int
    status: PrimaryBackfillOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBackfillOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryBackfillOverrideStatus) -> bool:
        match self.status:
            case PrimaryBackfillOverrideStatus.REQUESTED:
                return next_ == PrimaryBackfillOverrideStatus.GRANTED or next_ == PrimaryBackfillOverrideStatus.REVOKED
            case PrimaryBackfillOverrideStatus.GRANTED:
                match next_:
                    case PrimaryBackfillOverrideStatus.REVOKED | PrimaryBackfillOverrideStatus.EXPIRED:
                        return True
                return False
            case PrimaryBackfillOverrideStatus.REVOKED:
                return next_ == PrimaryBackfillOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryBackfillOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary backfill override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.version) + float(self.batch_size), 2)

    def copy(self) -> PrimaryBackfillOverride:
        return PrimaryBackfillOverride(
            code=self.code,
            title=self.title,
            version=self.version,
            approved=self.approved,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_backfill_override(code: str, title: str) -> PrimaryBackfillOverride:
    """Starts a primary backfill override in status requested."""
    return PrimaryBackfillOverride(
        code=code,
        title=title,
        version=0,
        approved=False,
        batch_size=0,
        status=PrimaryBackfillOverrideStatus.REQUESTED,
    )


class PrimaryBackfillOverrideRule(Protocol):
    """A rule a primary backfill override must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBackfillOverride) -> list[str]: ...


@dataclass
class PrimaryBackfillOverrideRequiredTitleRule:
    message: str

    def check(self, item: PrimaryBackfillOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBackfillOverrideRequiredCodeRule:
    message: str

    def check(self, item: PrimaryBackfillOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBackfillOverrideTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryBackfillOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBackfillOverrideValidator:
    """Runs every rule of a primary backfill override."""

    rules: list[PrimaryBackfillOverrideRule]

    def validate(self, item: PrimaryBackfillOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryBackfillOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBackfillOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_backfill_override_validator() -> PrimaryBackfillOverrideValidator:
    return PrimaryBackfillOverrideValidator(
        rules=[PrimaryBackfillOverrideRequiredTitleRule(message="primary backfill override needs a value"), PrimaryBackfillOverrideRequiredCodeRule(message="primary backfill override needs a value"), PrimaryBackfillOverrideTitleLengthRule(max_length=1000)],
    )


class PrimaryBackfillOverrideFactor(Protocol):
    """One step of the primary backfill override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryBackfillOverride, value: float) -> float: ...


@dataclass
class PercentPrimaryBackfillOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryBackfillOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryBackfillOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryBackfillOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryBackfillOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryBackfillOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitlePrimaryBackfillOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryBackfillOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryBackfillOverrideEngine:
    """Runs the primary backfill override steps in order and keeps a trace of each."""

    steps: list[PrimaryBackfillOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryBackfillOverride) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryBackfillOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_backfill_override_engine() -> PrimaryBackfillOverrideEngine:
    return PrimaryBackfillOverrideEngine(
        steps=[PercentPrimaryBackfillOverrideAdjuster(percent=17.1), RoundingPrimaryBackfillOverrideAdjuster(step=0.25), MinimumPrimaryBackfillOverrideAdjuster(minimum=19.4), TitlePrimaryBackfillOverrideAdjuster(factors={"central": 0.8, "retail": 1.26, "online": 1.32})],
        trace=[],
        floor=1.1,
        ceiling=9446.9,
    )


@dataclass
class PrimaryBackfillOverrideReport:
    """Totals of primary backfill overrides by title."""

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


def build_primary_backfill_override_report(
    title: str,
    items: list[PrimaryBackfillOverride],
    clock: Clock,
) -> PrimaryBackfillOverrideReport:
    groups: dict[str, list[PrimaryBackfillOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryBackfillOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return PrimaryBackfillOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_backfill_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-backfill-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_backfill_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
