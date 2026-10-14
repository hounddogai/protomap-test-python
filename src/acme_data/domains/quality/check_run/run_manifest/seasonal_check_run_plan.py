"""Seasonal check run plans: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SeasonalCheckRunPlanStatus(StrEnum):
    """Where a seasonal check run plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalCheckRunPlan:
    """A seasonal check run plan. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    created_at: int
    bytes_scanned: int
    region: str
    amount: float
    status: SeasonalCheckRunPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCheckRunPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCheckRunPlanStatus) -> bool:
        match self.status:
            case SeasonalCheckRunPlanStatus.PLANNED:
                match next_:
                    case SeasonalCheckRunPlanStatus.SCHEDULED:
                        return True
                return False
            case SeasonalCheckRunPlanStatus.SCHEDULED:
                match next_:
                    case SeasonalCheckRunPlanStatus.IN_PROGRESS | SeasonalCheckRunPlanStatus.CANCELLED:
                        return True
                return False
            case SeasonalCheckRunPlanStatus.IN_PROGRESS:
                match next_:
                    case SeasonalCheckRunPlanStatus.CANCELLED:
                        return True
                return False
            case SeasonalCheckRunPlanStatus.COMPLETED:
                return next_ == SeasonalCheckRunPlanStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalCheckRunPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal check run plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal check run plan'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.bytes_scanned) + float(self.created_at), 2)

    def copy(self) -> SeasonalCheckRunPlan:
        return SeasonalCheckRunPlan(
            code=self.code,
            label=self.label,
            name=self.name,
            created_at=self.created_at,
            bytes_scanned=self.bytes_scanned,
            region=self.region,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_check_run_plan(code: str, label: str) -> SeasonalCheckRunPlan:
    """Starts a seasonal check run plan in status planned."""
    return SeasonalCheckRunPlan(
        code=code,
        label=label,
        name="",
        created_at=0,
        bytes_scanned=0,
        region="",
        amount=0.0,
        status=SeasonalCheckRunPlanStatus.PLANNED,
    )


class SeasonalCheckRunPlanRule(Protocol):
    """A rule a seasonal check run plan must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCheckRunPlan) -> list[str]: ...


@dataclass
class SeasonalCheckRunPlanCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalCheckRunPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCheckRunPlanRegionLengthRule:
    max_length: int

    def check(self, item: SeasonalCheckRunPlan) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCheckRunPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalCheckRunPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class SeasonalCheckRunPlanCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalCheckRunPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalCheckRunPlanRequiredLabelRule:
    message: str

    def check(self, item: SeasonalCheckRunPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCheckRunPlanValidator:
    """Runs every rule of a seasonal check run plan."""

    rules: list[SeasonalCheckRunPlanRule]

    def validate(self, item: SeasonalCheckRunPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalCheckRunPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCheckRunPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_check_run_plan_validator() -> SeasonalCheckRunPlanValidator:
    return SeasonalCheckRunPlanValidator(
        rules=[SeasonalCheckRunPlanCodeLengthRule(max_length=120), SeasonalCheckRunPlanRegionLengthRule(max_length=120), SeasonalCheckRunPlanAllowedCodeRule(allowed=[]), SeasonalCheckRunPlanCodePrefixRule(prefix="OPS"), SeasonalCheckRunPlanRequiredLabelRule(message="seasonal check run plan needs a value")],
    )


class SeasonalCheckRunPlanStore(Protocol):
    """Keeps seasonal check run plans by code."""

    def find(self, code: str) -> SeasonalCheckRunPlan | None: ...

    def save(self, item: SeasonalCheckRunPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCheckRunPlan]: ...


@dataclass
class MemorySeasonalCheckRunPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCheckRunPlan]
    order: list[str]

    def find(self, code: str) -> SeasonalCheckRunPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCheckRunPlan) -> None:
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

    def list(self) -> list[SeasonalCheckRunPlan]:
        out: list[SeasonalCheckRunPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_check_run_plan_store() -> SeasonalCheckRunPlanStore:
    return MemorySeasonalCheckRunPlanStore(items={}, order=[])


@dataclass
class CachedSeasonalCheckRunPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCheckRunPlanStore
    entries: dict[str, SeasonalCheckRunPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCheckRunPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCheckRunPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCheckRunPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCheckRunPlan]:
        return self.inner.list()


def new_cached_seasonal_check_run_plan_store(
    inner: MemorySeasonalCheckRunPlanStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCheckRunPlanStore:
    return CachedSeasonalCheckRunPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCheckRunPlanQuery:
    """Selects seasonal check run plans. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCheckRunPlan) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCheckRunPlan]) -> list[SeasonalCheckRunPlan]:
        matched: list[SeasonalCheckRunPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_check_run_plans(
    store: SeasonalCheckRunPlanStore,
    query: SeasonalCheckRunPlanQuery,
) -> list[SeasonalCheckRunPlan]:
    return query.apply(store.list())


class SeasonalCheckRunPlanModifier(Protocol):
    """One step of the seasonal check run plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCheckRunPlan, value: float) -> float: ...


@dataclass
class RoundingSeasonalCheckRunPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalCheckRunPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalCheckRunPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalCheckRunPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalCheckRunPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalCheckRunPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalCheckRunPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalCheckRunPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalCheckRunPlanCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: SeasonalCheckRunPlan, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class SeasonalCheckRunPlanEngine:
    """Runs the seasonal check run plan steps in order and keeps a trace of each."""

    steps: list[SeasonalCheckRunPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalCheckRunPlan) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[SeasonalCheckRunPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_check_run_plan_engine(flags: Registry) -> SeasonalCheckRunPlanEngine:
    return SeasonalCheckRunPlanEngine(
        steps=[RoundingSeasonalCheckRunPlanAdjuster(step=0.25), CapSeasonalCheckRunPlanAdjuster(cap=29216.0), FlaggedSeasonalCheckRunPlanAdjuster(flags=flags, flag="seasonal-check-run-plan-adaptive", percent=6.2), TieredSeasonalCheckRunPlanAdjuster(bounds=[3020.0, 5412.0, 6364.0, 9672.0], rates=[1.08, 1.03, 0.93, 0.91]), SeasonalCheckRunPlanCreatedAtOffsetAdjuster(weight=1.77)],
        trace=[],
        floor=0.0,
        ceiling=73991.6,
    )


def seasonal_check_run_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_seasonal_check_run_plan(score: float) -> str:
    """Names the band a seasonal check run plan score falls in."""
    if score < 27.9:
        return "minimal"
    if score < 59.3:
        return "elevated"
    if score < 60.5:
        return "watch"
    if score < 71.8:
        return "critical"
    return "high"


def normalize_seasonal_check_run_plan_code(code: str) -> str:
    """Puts a seasonal check run plan code in its canonical SCRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRP-"):
        return clean
    return f"SCRP-{clean.replace(' ', '-')}"


def seasonal_check_run_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 565.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 565.0:
            break
        spent += amount
        accepted += 1
    return accepted
