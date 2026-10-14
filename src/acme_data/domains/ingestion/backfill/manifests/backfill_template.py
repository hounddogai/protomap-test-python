"""Backfill templates: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillTemplateStatus(StrEnum):
    """Where a backfill template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BackfillTemplate:
    """A backfill template. Its code is unique within a tenant."""

    code: str
    name: str
    minimum: float
    pinned: bool
    owner_team: str
    cost: float
    status: BackfillTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BackfillTemplateStatus) -> bool:
        match self.status:
            case BackfillTemplateStatus.DRAFT:
                return next_ == BackfillTemplateStatus.SUSPENDED
            case BackfillTemplateStatus.PENDING:
                match next_:
                    case BackfillTemplateStatus.SUSPENDED | BackfillTemplateStatus.CLOSED:
                        return True
                return False
            case BackfillTemplateStatus.ACTIVE:
                return next_ == BackfillTemplateStatus.SUSPENDED
            case BackfillTemplateStatus.SUSPENDED:
                match next_:
                    case BackfillTemplateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(self.minimum + self.cost, 2)

    def copy(self) -> BackfillTemplate:
        return BackfillTemplate(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            pinned=self.pinned,
            owner_team=self.owner_team,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_backfill_template(code: str, name: str) -> BackfillTemplate:
    """Starts a backfill template in status draft."""
    return BackfillTemplate(
        code=code,
        name=name,
        minimum=0.0,
        pinned=False,
        owner_team="",
        cost=0.0,
        status=BackfillTemplateStatus.DRAFT,
    )


class BackfillTemplateRule(Protocol):
    """A rule a backfill template must pass. Check returns its problems, or none."""

    def check(self, item: BackfillTemplate) -> list[str]: ...


@dataclass
class BackfillTemplateNameLengthRule:
    max_length: int

    def check(self, item: BackfillTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillTemplateCodeLengthRule:
    max_length: int

    def check(self, item: BackfillTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillTemplateRequiredNameRule:
    message: str

    def check(self, item: BackfillTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillTemplateMinimumRangeRule:
    min: float
    max: float

    def check(self, item: BackfillTemplate) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillTemplateValidator:
    """Runs every rule of a backfill template."""

    rules: list[BackfillTemplateRule]

    def validate(self, item: BackfillTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_template_validator() -> BackfillTemplateValidator:
    return BackfillTemplateValidator(
        rules=[BackfillTemplateNameLengthRule(max_length=32), BackfillTemplateCodeLengthRule(max_length=86400), BackfillTemplateRequiredNameRule(message="backfill template needs an entry"), BackfillTemplateMinimumRangeRule(min=5.1, max=4653.4)],
    )


class BackfillTemplateFactor(Protocol):
    """One step of the backfill template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillTemplate, value: float) -> float: ...


@dataclass
class CapBackfillTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillTemplateMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: BackfillTemplate, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class FlaggedBackfillTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBackfillTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBackfillTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamBackfillTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BackfillTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BackfillTemplateEngine:
    """Runs the backfill template steps in order and keeps a trace of each."""

    steps: list[BackfillTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BackfillTemplate) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[BackfillTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_backfill_template_engine(flags: Registry) -> BackfillTemplateEngine:
    return BackfillTemplateEngine(
        steps=[CapBackfillTemplateAdjuster(cap=23097.0), BackfillTemplateMinimumOffsetAdjuster(weight=0.31), FlaggedBackfillTemplateAdjuster(flags=flags, flag="backfill-template-global", percent=0.7), MinimumBackfillTemplateAdjuster(minimum=47.1), PercentBackfillTemplateAdjuster(percent=-21.0), OwnerTeamBackfillTemplateAdjuster(factors={"south": 1.08, "west": 0.74, "east": 0.82})],
        trace=[],
        floor=4.8,
        ceiling=36098.2,
    )


@dataclass
class BackfillTemplateReport:
    """Totals of backfill templates by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_backfill_template_report(
    title: str,
    items: list[BackfillTemplate],
    clock: Clock,
) -> BackfillTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return BackfillTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_backfill_template(score: float) -> str:
    """Names the band a backfill template score falls in."""
    if score < 28.3:
        return "ok"
    if score < 60.7:
        return "watch"
    if score < 61.6:
        return "high"
    if score < 86.3:
        return "low"
    return "critical"


def backfill_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52089.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52089.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_backfill_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
