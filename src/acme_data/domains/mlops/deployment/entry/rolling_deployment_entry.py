"""Rolling deployment entries: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDeploymentEntryStatus(StrEnum):
    """Where a rolling deployment entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingDeploymentEntry:
    """One rolling deployment entry, with what the planners need to act on it."""

    code: str
    name: str
    rate: float
    tags: list[str]
    segment: str
    status: RollingDeploymentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeploymentEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingDeploymentEntryStatus) -> bool:
        match self.status:
            case RollingDeploymentEntryStatus.PROPOSED:
                return next_ == RollingDeploymentEntryStatus.REJECTED or next_ == RollingDeploymentEntryStatus.WITHDRAWN
            case RollingDeploymentEntryStatus.APPROVED:
                match next_:
                    case RollingDeploymentEntryStatus.REJECTED | RollingDeploymentEntryStatus.WITHDRAWN:
                        return True
                return False
            case RollingDeploymentEntryStatus.REJECTED:
                match next_:
                    case RollingDeploymentEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingDeploymentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling deployment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> RollingDeploymentEntry:
        return RollingDeploymentEntry(
            code=self.code,
            name=self.name,
            rate=self.rate,
            tags=self.tags,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_deployment_entry(code: str, name: str) -> RollingDeploymentEntry:
    """Starts a rolling deployment entry in status proposed."""
    return RollingDeploymentEntry(
        code=code,
        name=name,
        rate=0.0,
        tags=[],
        segment="",
        status=RollingDeploymentEntryStatus.PROPOSED,
    )


class RollingDeploymentEntryRule(Protocol):
    """A rule a rolling deployment entry must pass. Check returns its problems, or none."""

    def check(self, item: RollingDeploymentEntry) -> list[str]: ...


@dataclass
class RollingDeploymentEntryRequiredCodeRule:
    message: str

    def check(self, item: RollingDeploymentEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDeploymentEntryCodePrefixRule:
    prefix: str

    def check(self, item: RollingDeploymentEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingDeploymentEntryNameLengthRule:
    max_length: int

    def check(self, item: RollingDeploymentEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeploymentEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingDeploymentEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class RollingDeploymentEntryValidator:
    """Runs every rule of a rolling deployment entry."""

    rules: list[RollingDeploymentEntryRule]

    def validate(self, item: RollingDeploymentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingDeploymentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDeploymentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_deployment_entry_validator() -> RollingDeploymentEntryValidator:
    return RollingDeploymentEntryValidator(
        rules=[RollingDeploymentEntryRequiredCodeRule(message="rolling deployment entry needs an entry"), RollingDeploymentEntryCodePrefixRule(prefix="OPS"), RollingDeploymentEntryNameLengthRule(max_length=64), RollingDeploymentEntryAllowedCodeRule(allowed=[])],
    )


class RollingDeploymentEntryModifier(Protocol):
    """One step of the rolling deployment entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDeploymentEntry, value: float) -> float: ...


@dataclass
class MinimumRollingDeploymentEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDeploymentEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollingDeploymentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDeploymentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingDeploymentEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingDeploymentEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingDeploymentEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDeploymentEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentRollingDeploymentEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RollingDeploymentEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingDeploymentEntryRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: RollingDeploymentEntry, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class RollingDeploymentEntryEngine:
    """Runs the rolling deployment entry steps in order and keeps a trace of each."""

    steps: list[RollingDeploymentEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDeploymentEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingDeploymentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_deployment_entry_engine(flags: Registry) -> RollingDeploymentEntryEngine:
    return RollingDeploymentEntryEngine(
        steps=[MinimumRollingDeploymentEntryAdjuster(minimum=8.6), FlaggedRollingDeploymentEntryAdjuster(flags=flags, flag="rolling-deployment-entry-adaptive", percent=4.4), TieredRollingDeploymentEntryAdjuster(bounds=[3483.0, 3592.0, 8926.0], rates=[1.03, 0.87, 1.12]), PercentRollingDeploymentEntryAdjuster(percent=8.6), SegmentRollingDeploymentEntryAdjuster(factors={"south": 1.1, "central": 1.13, "west": 1.16}), RollingDeploymentEntryRateOffsetAdjuster(weight=0.44)],
        trace=[],
        floor=1.2,
        ceiling=29038.2,
    )


@dataclass
class RollingDeploymentEntryView:
    """How screens and exports show a rolling deployment entry."""

    code_text: str
    name_text: str
    rate: str
    segment: str
    status_label: str


def to_rolling_deployment_entry_view(item: RollingDeploymentEntry) -> RollingDeploymentEntryView:
    return RollingDeploymentEntryView(
        code_text=item.code,
        name_text=item.name,
        rate=format(item.rate, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_deployment_entry_views(items: list[RollingDeploymentEntry]) -> list[RollingDeploymentEntryView]:
    views: list[RollingDeploymentEntryView] = []
    for item in items:
        views.append(to_rolling_deployment_entry_view(item))
    return views


def sum_rolling_deployment_entry_view(view: RollingDeploymentEntryView) -> float:
    parsed_rate = float(view.rate)
    return parsed_rate


@dataclass
class RollingDeploymentEntryReport:
    """Totals of rolling deployment entries by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_rolling_deployment_entry_report(
    title: str,
    items: list[RollingDeploymentEntry],
    clock: Clock,
) -> RollingDeploymentEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingDeploymentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_deployment_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_deployment_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-deployment-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
