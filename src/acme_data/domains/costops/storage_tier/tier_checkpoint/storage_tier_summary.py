"""Storage tier summaries: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierSummaryStatus(StrEnum):
    """Where a storage tier summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StorageTierSummary:
    """A storage tier summary as the storage tier team keeps it."""

    code: str
    title: str
    freshness_hours: int
    region: str
    minimum: float
    channel: str
    visible: bool
    status: StorageTierSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StorageTierSummaryStatus) -> bool:
        match self.status:
            case StorageTierSummaryStatus.DRAFT:
                match next_:
                    case StorageTierSummaryStatus.CLOSED:
                        return True
                return False
            case StorageTierSummaryStatus.PENDING:
                return next_ == StorageTierSummaryStatus.SUSPENDED or next_ == StorageTierSummaryStatus.CLOSED
            case StorageTierSummaryStatus.ACTIVE:
                match next_:
                    case StorageTierSummaryStatus.SUSPENDED | StorageTierSummaryStatus.CLOSED:
                        return True
                return False
            case StorageTierSummaryStatus.SUSPENDED:
                return next_ == StorageTierSummaryStatus.CLOSED
        return False

    def move_to(self, next_: StorageTierSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_load(self) -> float:
        return round(self.minimum - float(self.freshness_hours), 2)

    def copy(self) -> StorageTierSummary:
        return StorageTierSummary(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            region=self.region,
            minimum=self.minimum,
            channel=self.channel,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_storage_tier_summary(code: str, title: str) -> StorageTierSummary:
    """Starts a storage tier summary in status draft."""
    return StorageTierSummary(
        code=code,
        title=title,
        freshness_hours=0,
        region="",
        minimum=0.0,
        channel="",
        visible=False,
        status=StorageTierSummaryStatus.DRAFT,
    )


class StorageTierSummaryRule(Protocol):
    """A rule a storage tier summary must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierSummary) -> list[str]: ...


@dataclass
class StorageTierSummaryRequiredCodeRule:
    message: str

    def check(self, item: StorageTierSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StorageTierSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class StorageTierSummaryVisibleGuardRule:
    limit: int

    def check(self, item: StorageTierSummary) -> list[str]:
        if item.visible and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while visible"]
        return []


@dataclass
class StorageTierSummaryValidator:
    """Runs every rule of a storage tier summary."""

    rules: list[StorageTierSummaryRule]

    def validate(self, item: StorageTierSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_summary_validator() -> StorageTierSummaryValidator:
    return StorageTierSummaryValidator(
        rules=[StorageTierSummaryRequiredCodeRule(message="storage tier summary needs this field"), StorageTierSummaryAllowedCodeRule(allowed=[]), StorageTierSummaryVisibleGuardRule(limit=86400)],
    )


class StorageTierSummaryModifier(Protocol):
    """One step of the storage tier summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierSummary, value: float) -> float: ...


@dataclass
class RegionStorageTierSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: StorageTierSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedStorageTierSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStorageTierSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStorageTierSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierSummaryEngine:
    """Runs the storage tier summary steps in order and keeps a trace of each."""

    steps: list[StorageTierSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StorageTierSummary) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_storage_tier_summary_engine(flags: Registry) -> StorageTierSummaryEngine:
    return StorageTierSummaryEngine(
        steps=[RegionStorageTierSummaryAdjuster(factors={"north": 0.94, "south": 1.35, "retail": 0.8}), FlaggedStorageTierSummaryAdjuster(flags=flags, flag="storage-tier-summary-primary", percent=-1.2), MinimumStorageTierSummaryAdjuster(minimum=34.8), TieredStorageTierSummaryAdjuster(bounds=[2583.0, 4803.0], rates=[1.18, 1.12])],
        trace=[],
        floor=2.7,
        ceiling=93610.4,
    )


@dataclass
class StorageTierSummaryReport:
    """Totals of storage tier summaries by region."""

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


def build_storage_tier_summary_report(
    title: str,
    items: list[StorageTierSummary],
    clock: Clock,
) -> StorageTierSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_storage_tier_summary_code(code: str) -> str:
    """Puts a storage tier summary code in its canonical STS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STS-"):
        return clean
    return f"STS-{clean.replace(' ', '-')}"


def storage_tier_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
