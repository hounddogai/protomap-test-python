"""Domain allocations: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainAllocationStatus(StrEnum):
    """Where a domain allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DomainAllocation:
    """The record of a domain allocation and its current status."""

    code: str
    name: str
    threshold: float
    description: str
    version: int
    approved: bool
    visible: bool
    summary: str
    channel: str
    ratio: float
    window_days: int
    status: DomainAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DomainAllocationStatus) -> bool:
        match self.status:
            case DomainAllocationStatus.CREATED:
                match next_:
                    case DomainAllocationStatus.PUBLISHED:
                        return True
                return False
            case DomainAllocationStatus.VALIDATED:
                return next_ == DomainAllocationStatus.PUBLISHED or next_ == DomainAllocationStatus.RETIRED
            case DomainAllocationStatus.PUBLISHED:
                match next_:
                    case DomainAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(self.ratio - float(self.window_days), 2)

    def copy(self) -> DomainAllocation:
        return DomainAllocation(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            description=self.description,
            version=self.version,
            approved=self.approved,
            visible=self.visible,
            summary=self.summary,
            channel=self.channel,
            ratio=self.ratio,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_domain_allocation(code: str, name: str) -> DomainAllocation:
    """Starts a domain allocation in status created."""
    return DomainAllocation(
        code=code,
        name=name,
        threshold=0.0,
        description="",
        version=0,
        approved=False,
        visible=False,
        summary="",
        channel="",
        ratio=0.0,
        window_days=0,
        status=DomainAllocationStatus.CREATED,
    )


class DomainAllocationRule(Protocol):
    """A rule a domain allocation must pass. Check returns its problems, or none."""

    def check(self, item: DomainAllocation) -> list[str]: ...


@dataclass
class DomainAllocationWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DomainAllocation) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainAllocationRequiredDescriptionRule:
    message: str

    def check(self, item: DomainAllocation) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainAllocationAllowedChannelRule:
    allowed: list[str]

    def check(self, item: DomainAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is duplicated"]
        return []


@dataclass
class DomainAllocationCodePrefixRule:
    prefix: str

    def check(self, item: DomainAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainAllocationThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DomainAllocation) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainAllocationRatioRangeRule:
    min: float
    max: float

    def check(self, item: DomainAllocation) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class DomainAllocationValidator:
    """Runs every rule of a domain allocation."""

    rules: list[DomainAllocationRule]

    def validate(self, item: DomainAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_allocation_validator() -> DomainAllocationValidator:
    return DomainAllocationValidator(
        rules=[DomainAllocationWindowDaysRangeRule(min=32, max=3600), DomainAllocationRequiredDescriptionRule(message="domain allocation needs an entry"), DomainAllocationAllowedChannelRule(allowed=["regional", "strict", "legacy"]), DomainAllocationCodePrefixRule(prefix="OPS"), DomainAllocationThresholdRangeRule(min=1.1, max=3330.1), DomainAllocationRatioRangeRule(min=2.2, max=2910.9)],
    )


class DomainAllocationStep(Protocol):
    """One step of the domain allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainAllocation, value: float) -> float: ...


@dataclass
class FlaggedDomainAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDomainAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDomainAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DomainAllocationEngine:
    """Runs the domain allocation steps in order and keeps a trace of each."""

    steps: list[DomainAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainAllocation) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_allocation_engine(flags: Registry) -> DomainAllocationEngine:
    return DomainAllocationEngine(
        steps=[FlaggedDomainAllocationAdjuster(flags=flags, flag="domain-allocation-legacy", percent=3.5), MinimumDomainAllocationAdjuster(minimum=12.5), TieredDomainAllocationAdjuster(bounds=[7542.0, 8852.0, 9874.0], rates=[1.08, 1.13, 1.17])],
        trace=[],
        floor=3.7,
        ceiling=64358.7,
    )


@dataclass
class DomainAllocationView:
    """How screens and exports show a domain allocation."""

    code_text: str
    name: str
    threshold: str
    description: str
    version: str
    approved: str
    visible: str
    summary: str
    channel: str
    ratio: str
    window_days: str
    status_label: str


def to_domain_allocation_view(item: DomainAllocation) -> DomainAllocationView:
    return DomainAllocationView(
        code_text=item.code,
        name=truncate(item.name, 80),
        threshold=format(item.threshold, ".2f"),
        description=item.description,
        version=str(item.version),
        approved=f"{item.approved}",
        visible=f"{item.visible}",
        summary=item.summary,
        channel=item.channel,
        ratio=format(item.ratio, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_domain_allocation_views(items: list[DomainAllocation]) -> list[DomainAllocationView]:
    views: list[DomainAllocationView] = []
    for item in items:
        views.append(to_domain_allocation_view(item))
    return views


def sum_domain_allocation_view(view: DomainAllocationView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_version = int(view.version)
    parsed_ratio = float(view.ratio)
    return parsed_threshold + float(parsed_version) + parsed_ratio


@dataclass
class DomainAllocationReport:
    """Totals of domain allocations by channel."""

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


def build_domain_allocation_report(
    title: str,
    items: list[DomainAllocation],
    clock: Clock,
) -> DomainAllocationReport:
    groups: dict[str, list[DomainAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return DomainAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def domain_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79037.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79037.0:
            break
        spent += amount
        accepted += 1
    return accepted
