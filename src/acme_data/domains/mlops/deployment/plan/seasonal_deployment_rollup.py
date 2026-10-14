"""Seasonal deployment rollups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SeasonalDeploymentRollupStatus(StrEnum):
    """Where a seasonal deployment rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalDeploymentRollup:
    """A seasonal deployment rollup as the deployment team keeps it."""

    code: str
    title: str
    reviewer: str
    maximum: float
    summary: str
    status: SeasonalDeploymentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDeploymentRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDeploymentRollupStatus) -> bool:
        match self.status:
            case SeasonalDeploymentRollupStatus.IDLE:
                match next_:
                    case SeasonalDeploymentRollupStatus.STOPPED:
                        return True
                return False
            case SeasonalDeploymentRollupStatus.WARMING:
                return next_ == SeasonalDeploymentRollupStatus.DRAINING
            case SeasonalDeploymentRollupStatus.READY:
                return next_ == SeasonalDeploymentRollupStatus.STOPPED
            case SeasonalDeploymentRollupStatus.DRAINING:
                match next_:
                    case SeasonalDeploymentRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDeploymentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal deployment rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> SeasonalDeploymentRollup:
        return SeasonalDeploymentRollup(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            maximum=self.maximum,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_deployment_rollup(code: str, title: str) -> SeasonalDeploymentRollup:
    """Starts a seasonal deployment rollup in status idle."""
    return SeasonalDeploymentRollup(
        code=code,
        title=title,
        reviewer="",
        maximum=0.0,
        summary="",
        status=SeasonalDeploymentRollupStatus.IDLE,
    )


class SeasonalDeploymentRollupRule(Protocol):
    """A rule a seasonal deployment rollup must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDeploymentRollup) -> list[str]: ...


@dataclass
class SeasonalDeploymentRollupRequiredCodeRule:
    message: str

    def check(self, item: SeasonalDeploymentRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDeploymentRollupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SeasonalDeploymentRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class SeasonalDeploymentRollupCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalDeploymentRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDeploymentRollupRequiredSummaryRule:
    message: str

    def check(self, item: SeasonalDeploymentRollup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDeploymentRollupValidator:
    """Runs every rule of a seasonal deployment rollup."""

    rules: list[SeasonalDeploymentRollupRule]

    def validate(self, item: SeasonalDeploymentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDeploymentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDeploymentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_deployment_rollup_validator() -> SeasonalDeploymentRollupValidator:
    return SeasonalDeploymentRollupValidator(
        rules=[SeasonalDeploymentRollupRequiredCodeRule(message="seasonal deployment rollup needs a value"), SeasonalDeploymentRollupAllowedTitleRule(allowed=["pending"]), SeasonalDeploymentRollupCodeLengthRule(max_length=1000), SeasonalDeploymentRollupRequiredSummaryRule(message="seasonal deployment rollup needs a value")],
    )


class SeasonalDeploymentRollupStore(Protocol):
    """Keeps seasonal deployment rollups by code."""

    def find(self, code: str) -> SeasonalDeploymentRollup | None: ...

    def save(self, item: SeasonalDeploymentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDeploymentRollup]: ...


@dataclass
class MemorySeasonalDeploymentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDeploymentRollup]
    order: list[str]

    def find(self, code: str) -> SeasonalDeploymentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDeploymentRollup) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[SeasonalDeploymentRollup]:
        out: list[SeasonalDeploymentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_deployment_rollup_store() -> SeasonalDeploymentRollupStore:
    return MemorySeasonalDeploymentRollupStore(items={}, order=[])


@dataclass
class CachedSeasonalDeploymentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDeploymentRollupStore
    entries: dict[str, SeasonalDeploymentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDeploymentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDeploymentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDeploymentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDeploymentRollup]:
        return self.inner.list()


def new_cached_seasonal_deployment_rollup_store(
    inner: MemorySeasonalDeploymentRollupStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDeploymentRollupStore:
    return CachedSeasonalDeploymentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDeploymentRollupQuery:
    """Selects seasonal deployment rollups. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDeploymentRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDeploymentRollup]) -> list[SeasonalDeploymentRollup]:
        matched: list[SeasonalDeploymentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_deployment_rollups(
    store: SeasonalDeploymentRollupStore,
    query: SeasonalDeploymentRollupQuery,
) -> list[SeasonalDeploymentRollup]:
    return query.apply(store.list())


class SeasonalDeploymentRollupModifier(Protocol):
    """One step of the seasonal deployment rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDeploymentRollup, value: float) -> float: ...


@dataclass
class FlaggedSeasonalDeploymentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalDeploymentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalDeploymentRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDeploymentRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalDeploymentRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalDeploymentRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalDeploymentRollupEngine:
    """Runs the seasonal deployment rollup steps in order and keeps a trace of each."""

    steps: list[SeasonalDeploymentRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalDeploymentRollup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SeasonalDeploymentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_deployment_rollup_engine(flags: Registry) -> SeasonalDeploymentRollupEngine:
    return SeasonalDeploymentRollupEngine(
        steps=[FlaggedSeasonalDeploymentRollupAdjuster(flags=flags, flag="seasonal-deployment-rollup-capped", percent=-6.2), TieredSeasonalDeploymentRollupAdjuster(bounds=[1180.0, 1444.0, 1707.0, 9844.0], rates=[0.94, 0.85, 0.82, 0.92]), PercentSeasonalDeploymentRollupAdjuster(percent=-24.9)],
        trace=[],
        floor=3.2,
        ceiling=49944.8,
    )


def seasonal_deployment_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def seasonal_deployment_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28445.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28445.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_deployment_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_deployment_rollup_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
