"""Rolling deployment adjustments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDeploymentAdjustmentStatus(StrEnum):
    """Where a rolling deployment adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingDeploymentAdjustment:
    """A rolling deployment adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    margin: float
    ceiling: float
    archived: bool
    timezone: str
    ratio: float
    tags: list[str]
    pinned: bool
    status: RollingDeploymentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeploymentAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingDeploymentAdjustmentStatus) -> bool:
        match self.status:
            case RollingDeploymentAdjustmentStatus.DRAFT:
                return next_ == RollingDeploymentAdjustmentStatus.ACTIVE
            case RollingDeploymentAdjustmentStatus.PENDING:
                return next_ == RollingDeploymentAdjustmentStatus.SUSPENDED
            case RollingDeploymentAdjustmentStatus.ACTIVE:
                match next_:
                    case RollingDeploymentAdjustmentStatus.SUSPENDED | RollingDeploymentAdjustmentStatus.CLOSED:
                        return True
                return False
            case RollingDeploymentAdjustmentStatus.SUSPENDED:
                return next_ == RollingDeploymentAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: RollingDeploymentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling deployment adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.duration_minutes) - self.ceiling, 2)

    def copy(self) -> RollingDeploymentAdjustment:
        return RollingDeploymentAdjustment(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            margin=self.margin,
            ceiling=self.ceiling,
            archived=self.archived,
            timezone=self.timezone,
            ratio=self.ratio,
            tags=self.tags,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_deployment_adjustment(code: str, title: str) -> RollingDeploymentAdjustment:
    """Starts a rolling deployment adjustment in status draft."""
    return RollingDeploymentAdjustment(
        code=code,
        title=title,
        duration_minutes=0,
        margin=0.0,
        ceiling=0.0,
        archived=False,
        timezone="",
        ratio=0.0,
        tags=[],
        pinned=False,
        status=RollingDeploymentAdjustmentStatus.DRAFT,
    )


class RollingDeploymentAdjustmentRule(Protocol):
    """A rule a rolling deployment adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RollingDeploymentAdjustment) -> list[str]: ...


@dataclass
class RollingDeploymentAdjustmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingDeploymentAdjustment) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RollingDeploymentAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: RollingDeploymentAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDeploymentAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: RollingDeploymentAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDeploymentAdjustmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RollingDeploymentAdjustment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class RollingDeploymentAdjustmentValidator:
    """Runs every rule of a rolling deployment adjustment."""

    rules: list[RollingDeploymentAdjustmentRule]

    def validate(self, item: RollingDeploymentAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingDeploymentAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDeploymentAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_deployment_adjustment_validator() -> RollingDeploymentAdjustmentValidator:
    return RollingDeploymentAdjustmentValidator(
        rules=[RollingDeploymentAdjustmentRatioRangeRule(min=2.0, max=1711.6), RollingDeploymentAdjustmentRequiredTitleRule(message="rolling deployment adjustment needs an entry"), RollingDeploymentAdjustmentRequiredCodeRule(message="rolling deployment adjustment needs this field"), RollingDeploymentAdjustmentDurationMinutesRangeRule(min=1000, max=86400)],
    )


class RollingDeploymentAdjustmentAdjuster(Protocol):
    """One step of the rolling deployment adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDeploymentAdjustment, value: float) -> float: ...


@dataclass
class RoundingRollingDeploymentAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDeploymentAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRollingDeploymentAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDeploymentAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollingDeploymentAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingDeploymentAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleRollingDeploymentAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingDeploymentAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingDeploymentAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDeploymentAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingDeploymentAdjustmentEngine:
    """Runs the rolling deployment adjustment steps in order and keeps a trace of each."""

    steps: list[RollingDeploymentAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDeploymentAdjustment) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[RollingDeploymentAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_deployment_adjustment_engine() -> RollingDeploymentAdjustmentEngine:
    return RollingDeploymentAdjustmentEngine(
        steps=[RoundingRollingDeploymentAdjustmentAdjuster(step=0.1), MinimumRollingDeploymentAdjustmentAdjuster(minimum=22.6), TieredRollingDeploymentAdjustmentAdjuster(bounds=[4043.0, 5829.0, 7100.0, 7672.0], rates=[1.09, 1.15, 0.83, 1.16]), TitleRollingDeploymentAdjustmentAdjuster(factors={"west": 1.01}), PercentRollingDeploymentAdjustmentAdjuster(percent=-20.4)],
        trace=[],
        floor=4.8,
        ceiling=2731.3,
    )


@dataclass
class RollingDeploymentAdjustmentView:
    """How screens and exports show a rolling deployment adjustment."""

    code: str
    title_text: str
    duration_minutes: str
    margin: str
    ceiling_text: str
    archived: str
    timezone: str
    ratio: str
    pinned_text: str
    status_label: str


def to_rolling_deployment_adjustment_view(item: RollingDeploymentAdjustment) -> RollingDeploymentAdjustmentView:
    return RollingDeploymentAdjustmentView(
        code=item.code,
        title_text=item.title,
        duration_minutes=str(item.duration_minutes),
        margin=format(item.margin, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        archived=f"{item.archived}",
        timezone=item.timezone,
        ratio=format(item.ratio, ".2f"),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_deployment_adjustment_views(
    items: list[RollingDeploymentAdjustment],
) -> list[RollingDeploymentAdjustmentView]:
    views: list[RollingDeploymentAdjustmentView] = []
    for item in items:
        views.append(to_rolling_deployment_adjustment_view(item))
    return views


def sum_rolling_deployment_adjustment_view(view: RollingDeploymentAdjustmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_margin = float(view.margin)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_duration_minutes) + parsed_margin + parsed_ceiling


@dataclass
class RollingDeploymentAdjustmentReport:
    """Totals of rolling deployment adjustments by title."""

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


def build_rolling_deployment_adjustment_report(
    title: str,
    items: list[RollingDeploymentAdjustment],
    clock: Clock,
) -> RollingDeploymentAdjustmentReport:
    groups: dict[str, list[RollingDeploymentAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingDeploymentAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return RollingDeploymentAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_deployment_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_deployment_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_rolling_deployment_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-deployment-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_deployment_adjustment_code(code: str) -> str:
    """Puts a rolling deployment adjustment code in its canonical RDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDA-"):
        return clean
    return f"RDA-{clean.replace(' ', '-')}"
