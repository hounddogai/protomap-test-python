"""Default metric targets: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultMetricTargetStatus(StrEnum):
    """Where a default metric target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultMetricTarget:
    """A default metric target as the metric team keeps it."""

    code: str
    label: str
    pinned: bool
    starts_at: int
    limit: int
    status: DefaultMetricTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMetricTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultMetricTargetStatus) -> bool:
        match self.status:
            case DefaultMetricTargetStatus.NEW:
                return next_ == DefaultMetricTargetStatus.DONE
            case DefaultMetricTargetStatus.QUEUED:
                match next_:
                    case DefaultMetricTargetStatus.RUNNING | DefaultMetricTargetStatus.DONE:
                        return True
                return False
            case DefaultMetricTargetStatus.RUNNING:
                match next_:
                    case DefaultMetricTargetStatus.FAILED:
                        return True
                return False
            case DefaultMetricTargetStatus.DONE:
                return next_ == DefaultMetricTargetStatus.FAILED
        return False

    def move_to(self, next_: DefaultMetricTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default metric target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default metric target'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.starts_at) * float(self.limit), 2)

    def copy(self) -> DefaultMetricTarget:
        return DefaultMetricTarget(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            starts_at=self.starts_at,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_metric_target(code: str, label: str) -> DefaultMetricTarget:
    """Starts a default metric target in status new."""
    return DefaultMetricTarget(
        code=code,
        label=label,
        pinned=False,
        starts_at=0,
        limit=0,
        status=DefaultMetricTargetStatus.NEW,
    )


class DefaultMetricTargetRule(Protocol):
    """A rule a default metric target must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMetricTarget) -> list[str]: ...


@dataclass
class DefaultMetricTargetCodePrefixRule:
    prefix: str

    def check(self, item: DefaultMetricTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultMetricTargetLabelLengthRule:
    max_length: int

    def check(self, item: DefaultMetricTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMetricTargetRequiredCodeRule:
    message: str

    def check(self, item: DefaultMetricTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMetricTargetValidator:
    """Runs every rule of a default metric target."""

    rules: list[DefaultMetricTargetRule]

    def validate(self, item: DefaultMetricTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultMetricTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMetricTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_metric_target_validator() -> DefaultMetricTargetValidator:
    return DefaultMetricTargetValidator(
        rules=[DefaultMetricTargetCodePrefixRule(prefix="ACM"), DefaultMetricTargetLabelLengthRule(max_length=16), DefaultMetricTargetRequiredCodeRule(message="default metric target needs a value")],
    )


class DefaultMetricTargetAdjuster(Protocol):
    """One step of the default metric target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMetricTarget, value: float) -> float: ...


@dataclass
class FlaggedDefaultMetricTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultMetricTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultMetricTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultMetricTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultMetricTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultMetricTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultMetricTargetEngine:
    """Runs the default metric target steps in order and keeps a trace of each."""

    steps: list[DefaultMetricTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultMetricTarget) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[DefaultMetricTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_metric_target_engine(flags: Registry) -> DefaultMetricTargetEngine:
    return DefaultMetricTargetEngine(
        steps=[FlaggedDefaultMetricTargetAdjuster(flags=flags, flag="default-metric-target-rolling", percent=-1.4), CapDefaultMetricTargetAdjuster(cap=1809.0), RoundingDefaultMetricTargetAdjuster(step=0.1)],
        trace=[],
        floor=3.5,
        ceiling=80277.6,
    )


@dataclass
class DefaultMetricTargetView:
    """How screens and exports show a default metric target."""

    code: str
    label: str
    pinned: str
    starts_at: str
    limit: str
    status_label: str


def to_default_metric_target_view(item: DefaultMetricTarget) -> DefaultMetricTargetView:
    return DefaultMetricTargetView(
        code=item.code,
        label=truncate(item.label, 80),
        pinned=f"{item.pinned}",
        starts_at=str(item.starts_at),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_default_metric_target_views(items: list[DefaultMetricTarget]) -> list[DefaultMetricTargetView]:
    views: list[DefaultMetricTargetView] = []
    for item in items:
        views.append(to_default_metric_target_view(item))
    return views


def sum_default_metric_target_view(view: DefaultMetricTargetView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_limit = int(view.limit)
    return float(parsed_starts_at) + float(parsed_limit)


@dataclass
class DefaultMetricTargetReport:
    """Totals of default metric targets by label."""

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


def build_default_metric_target_report(
    title: str,
    items: list[DefaultMetricTarget],
    clock: Clock,
) -> DefaultMetricTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultMetricTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_metric_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_default_metric_target(score: float) -> str:
    """Names the band a default metric target score falls in."""
    if score < 30.2:
        return "ok"
    if score < 35.7:
        return "watch"
    if score < 52.3:
        return "medium"
    return "critical"


def probe_default_metric_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-metric-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def default_metric_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
