"""Default cache entry rollups: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultCacheEntryRollupStatus(StrEnum):
    """Where a default cache entry rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultCacheEntryRollup:
    """A default cache entry rollup. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    title: str
    ends_at: int
    window_days: int
    version: int
    freshness_hours: int
    score: float
    quantity: int
    approved: bool
    status: DefaultCacheEntryRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCacheEntryRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultCacheEntryRollupStatus) -> bool:
        match self.status:
            case DefaultCacheEntryRollupStatus.PLANNED:
                match next_:
                    case DefaultCacheEntryRollupStatus.IN_PROGRESS | DefaultCacheEntryRollupStatus.CANCELLED:
                        return True
                return False
            case DefaultCacheEntryRollupStatus.SCHEDULED:
                return next_ == DefaultCacheEntryRollupStatus.CANCELLED
            case DefaultCacheEntryRollupStatus.IN_PROGRESS:
                return next_ == DefaultCacheEntryRollupStatus.COMPLETED or next_ == DefaultCacheEntryRollupStatus.CANCELLED
            case DefaultCacheEntryRollupStatus.COMPLETED:
                return next_ == DefaultCacheEntryRollupStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultCacheEntryRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cache entry rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(float(self.window_days) - self.score, 2)

    def copy(self) -> DefaultCacheEntryRollup:
        return DefaultCacheEntryRollup(
            code=self.code,
            label=self.label,
            rate=self.rate,
            title=self.title,
            ends_at=self.ends_at,
            window_days=self.window_days,
            version=self.version,
            freshness_hours=self.freshness_hours,
            score=self.score,
            quantity=self.quantity,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_cache_entry_rollup(code: str, label: str) -> DefaultCacheEntryRollup:
    """Starts a default cache entry rollup in status planned."""
    return DefaultCacheEntryRollup(
        code=code,
        label=label,
        rate=0.0,
        title="",
        ends_at=0,
        window_days=0,
        version=0,
        freshness_hours=0,
        score=0.0,
        quantity=0,
        approved=False,
        status=DefaultCacheEntryRollupStatus.PLANNED,
    )


class DefaultCacheEntryRollupRule(Protocol):
    """A rule a default cache entry rollup must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCacheEntryRollup) -> list[str]: ...


@dataclass
class DefaultCacheEntryRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultCacheEntryRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class DefaultCacheEntryRollupCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCacheEntryRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCacheEntryRollupCodeLengthRule:
    max_length: int

    def check(self, item: DefaultCacheEntryRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCacheEntryRollupValidator:
    """Runs every rule of a default cache entry rollup."""

    rules: list[DefaultCacheEntryRollupRule]

    def validate(self, item: DefaultCacheEntryRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCacheEntryRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCacheEntryRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cache_entry_rollup_validator() -> DefaultCacheEntryRollupValidator:
    return DefaultCacheEntryRollupValidator(
        rules=[DefaultCacheEntryRollupAllowedCodeRule(allowed=["pending"]), DefaultCacheEntryRollupCodePrefixRule(prefix="REF"), DefaultCacheEntryRollupCodeLengthRule(max_length=64)],
    )


class DefaultCacheEntryRollupModifier(Protocol):
    """One step of the default cache entry rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCacheEntryRollup, value: float) -> float: ...


@dataclass
class RoundingDefaultCacheEntryRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCacheEntryRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDefaultCacheEntryRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultCacheEntryRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultCacheEntryRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCacheEntryRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelDefaultCacheEntryRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultCacheEntryRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultCacheEntryRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCacheEntryRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCacheEntryRollupEngine:
    """Runs the default cache entry rollup steps in order and keeps a trace of each."""

    steps: list[DefaultCacheEntryRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultCacheEntryRollup) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[DefaultCacheEntryRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_cache_entry_rollup_engine(flags: Registry) -> DefaultCacheEntryRollupEngine:
    return DefaultCacheEntryRollupEngine(
        steps=[RoundingDefaultCacheEntryRollupAdjuster(step=5.0), CapDefaultCacheEntryRollupAdjuster(cap=24487.0), PercentDefaultCacheEntryRollupAdjuster(percent=-0.1), LabelDefaultCacheEntryRollupAdjuster(factors={"south": 1.01}), FlaggedDefaultCacheEntryRollupAdjuster(flags=flags, flag="default-cache-entry-rollup-regional", percent=9.0)],
        trace=[],
        floor=1.8,
        ceiling=40367.7,
    )


@dataclass
class DefaultCacheEntryRollupView:
    """How screens and exports show a default cache entry rollup."""

    code: str
    label_text: str
    rate: str
    title: str
    ends_at: str
    window_days: str
    version: str
    freshness_hours: str
    score: str
    quantity: str
    approved: str
    status_label: str


def to_default_cache_entry_rollup_view(item: DefaultCacheEntryRollup) -> DefaultCacheEntryRollupView:
    return DefaultCacheEntryRollupView(
        code=truncate(item.code, 64),
        label_text=item.label,
        rate=format(item.rate, ".2f"),
        title=truncate(item.title, 40),
        ends_at=str(item.ends_at),
        window_days=str(item.window_days),
        version=str(item.version),
        freshness_hours=str(item.freshness_hours),
        score=format(item.score, ".2f"),
        quantity=str(item.quantity),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_default_cache_entry_rollup_views(items: list[DefaultCacheEntryRollup]) -> list[DefaultCacheEntryRollupView]:
    views: list[DefaultCacheEntryRollupView] = []
    for item in items:
        views.append(to_default_cache_entry_rollup_view(item))
    return views


def sum_default_cache_entry_rollup_view(view: DefaultCacheEntryRollupView) -> float:
    parsed_rate = float(view.rate)
    parsed_ends_at = int(view.ends_at)
    parsed_window_days = int(view.window_days)
    return parsed_rate + float(parsed_ends_at) + float(parsed_window_days)


def default_cache_entry_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92370.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92370.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_cache_entry_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_cache_entry_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cache-entry-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def default_cache_entry_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
