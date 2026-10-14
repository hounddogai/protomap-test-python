"""Pending cache entry rollups: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingCacheEntryRollupStatus(StrEnum):
    """Where a pending cache entry rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingCacheEntryRollup:
    """The record of a pending cache entry rollup and its current status."""

    code: str
    title: str
    feature_name: str
    floor_value: float
    label: str
    window_days: int
    status: PendingCacheEntryRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCacheEntryRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingCacheEntryRollupStatus) -> bool:
        match self.status:
            case PendingCacheEntryRollupStatus.DRAFT:
                return next_ == PendingCacheEntryRollupStatus.PENDING or next_ == PendingCacheEntryRollupStatus.SUSPENDED
            case PendingCacheEntryRollupStatus.PENDING:
                match next_:
                    case PendingCacheEntryRollupStatus.ACTIVE | PendingCacheEntryRollupStatus.CLOSED:
                        return True
                return False
            case PendingCacheEntryRollupStatus.ACTIVE:
                match next_:
                    case PendingCacheEntryRollupStatus.SUSPENDED | PendingCacheEntryRollupStatus.CLOSED:
                        return True
                return False
            case PendingCacheEntryRollupStatus.SUSPENDED:
                match next_:
                    case PendingCacheEntryRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingCacheEntryRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cache entry rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(self.floor_value * float(self.window_days), 2)

    def copy(self) -> PendingCacheEntryRollup:
        return PendingCacheEntryRollup(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            floor_value=self.floor_value,
            label=self.label,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_cache_entry_rollup(code: str, title: str) -> PendingCacheEntryRollup:
    """Starts a pending cache entry rollup in status draft."""
    return PendingCacheEntryRollup(
        code=code,
        title=title,
        feature_name="",
        floor_value=0.0,
        label="",
        window_days=0,
        status=PendingCacheEntryRollupStatus.DRAFT,
    )


class PendingCacheEntryRollupRule(Protocol):
    """A rule a pending cache entry rollup must pass. Check returns its problems, or none."""

    def check(self, item: PendingCacheEntryRollup) -> list[str]: ...


@dataclass
class PendingCacheEntryRollupWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingCacheEntryRollup) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCacheEntryRollupRequiredLabelRule:
    message: str

    def check(self, item: PendingCacheEntryRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntryRollupFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PendingCacheEntryRollup) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class PendingCacheEntryRollupRequiredFeatureNameRule:
    message: str

    def check(self, item: PendingCacheEntryRollup) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntryRollupCodePrefixRule:
    prefix: str

    def check(self, item: PendingCacheEntryRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingCacheEntryRollupValidator:
    """Runs every rule of a pending cache entry rollup."""

    rules: list[PendingCacheEntryRollupRule]

    def validate(self, item: PendingCacheEntryRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCacheEntryRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCacheEntryRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cache_entry_rollup_validator() -> PendingCacheEntryRollupValidator:
    return PendingCacheEntryRollupValidator(
        rules=[PendingCacheEntryRollupWindowDaysRangeRule(min=3600, max=3600), PendingCacheEntryRollupRequiredLabelRule(message="pending cache entry rollup needs a value"), PendingCacheEntryRollupFloorValueRangeRule(min=2.9, max=2820.8), PendingCacheEntryRollupRequiredFeatureNameRule(message="pending cache entry rollup needs a value"), PendingCacheEntryRollupCodePrefixRule(prefix="REF")],
    )


class PendingCacheEntryRollupModifier(Protocol):
    """One step of the pending cache entry rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCacheEntryRollup, value: float) -> float: ...


@dataclass
class CapPendingCacheEntryRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingCacheEntryRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitlePendingCacheEntryRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingCacheEntryRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingCacheEntryRollupFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: PendingCacheEntryRollup, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class TieredPendingCacheEntryRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCacheEntryRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingCacheEntryRollupEngine:
    """Runs the pending cache entry rollup steps in order and keeps a trace of each."""

    steps: list[PendingCacheEntryRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingCacheEntryRollup) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[PendingCacheEntryRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_cache_entry_rollup_engine() -> PendingCacheEntryRollupEngine:
    return PendingCacheEntryRollupEngine(
        steps=[CapPendingCacheEntryRollupAdjuster(cap=28156.0), TitlePendingCacheEntryRollupAdjuster(factors={"west": 1.23}), PendingCacheEntryRollupFloorValueOffsetAdjuster(weight=1.72), TieredPendingCacheEntryRollupAdjuster(bounds=[643.0, 2772.0, 3259.0], rates=[0.97, 0.89, 1.05])],
        trace=[],
        floor=4.8,
        ceiling=92848.1,
    )


@dataclass
class PendingCacheEntryRollupView:
    """How screens and exports show a pending cache entry rollup."""

    code: str
    title: str
    feature_name: str
    floor_value_text: str
    label: str
    window_days_text: str
    status_label: str


def to_pending_cache_entry_rollup_view(item: PendingCacheEntryRollup) -> PendingCacheEntryRollupView:
    return PendingCacheEntryRollupView(
        code=item.code,
        title=truncate(item.title, 80),
        feature_name=item.feature_name,
        floor_value_text=format(item.floor_value, ".2f"),
        label=item.label,
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_pending_cache_entry_rollup_views(items: list[PendingCacheEntryRollup]) -> list[PendingCacheEntryRollupView]:
    views: list[PendingCacheEntryRollupView] = []
    for item in items:
        views.append(to_pending_cache_entry_rollup_view(item))
    return views


def sum_pending_cache_entry_rollup_view(view: PendingCacheEntryRollupView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_window_days = int(view.window_days_text)
    return parsed_floor_value + float(parsed_window_days)


@dataclass
class PendingCacheEntryRollupReport:
    """Totals of pending cache entry rollups by title."""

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


def build_pending_cache_entry_rollup_report(
    title: str,
    items: list[PendingCacheEntryRollup],
    clock: Clock,
) -> PendingCacheEntryRollupReport:
    groups: dict[str, list[PendingCacheEntryRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingCacheEntryRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PendingCacheEntryRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_cache_entry_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_cache_entry_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-cache-entry-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_cache_entry_rollup_code(code: str) -> str:
    """Puts a pending cache entry rollup code in its canonical PCER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCER-"):
        return clean
    return f"PCER-{clean.replace(' ', '-')}"
