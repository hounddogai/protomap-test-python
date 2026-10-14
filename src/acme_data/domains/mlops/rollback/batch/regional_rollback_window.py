"""Regional rollback windows: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.pending_run_manifest.pending_training_run_mapping import (
    pending_training_run_mapping_weight,
)
from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_budget import (
    PrimaryTrainingRunBudget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalRollbackWindowStatus(StrEnum):
    """Where a regional rollback window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalRollbackWindow:
    """One regional rollback window, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    floor_value: float
    row_count: int
    contact_email: str
    model_id: str
    checksum: str
    status: RegionalRollbackWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRollbackWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalRollbackWindowStatus) -> bool:
        match self.status:
            case RegionalRollbackWindowStatus.NEW:
                match next_:
                    case RegionalRollbackWindowStatus.QUEUED | RegionalRollbackWindowStatus.FAILED:
                        return True
                return False
            case RegionalRollbackWindowStatus.QUEUED:
                match next_:
                    case RegionalRollbackWindowStatus.RUNNING | RegionalRollbackWindowStatus.DONE:
                        return True
                return False
            case RegionalRollbackWindowStatus.RUNNING:
                match next_:
                    case RegionalRollbackWindowStatus.DONE:
                        return True
                return False
            case RegionalRollbackWindowStatus.DONE:
                return next_ == RegionalRollbackWindowStatus.FAILED
        return False

    def move_to(self, next_: RegionalRollbackWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rollback window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.row_count) + self.floor_value, 2)

    def copy(self) -> RegionalRollbackWindow:
        return RegionalRollbackWindow(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            floor_value=self.floor_value,
            row_count=self.row_count,
            contact_email=self.contact_email,
            model_id=self.model_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_rollback_window(code: str, title: str) -> RegionalRollbackWindow:
    """Starts a regional rollback window in status new."""
    return RegionalRollbackWindow(
        code=code,
        title=title,
        bytes_scanned=0,
        floor_value=0.0,
        row_count=0,
        contact_email="",
        model_id="",
        checksum="",
        status=RegionalRollbackWindowStatus.NEW,
    )


class RegionalRollbackWindowRule(Protocol):
    """A rule a regional rollback window must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRollbackWindow) -> list[str]: ...


@dataclass
class RegionalRollbackWindowCodeLengthRule:
    max_length: int

    def check(self, item: RegionalRollbackWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRollbackWindowRequiredModelIdRule:
    message: str

    def check(self, item: RegionalRollbackWindow) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRollbackWindowRequiredContactEmailRule:
    message: str

    def check(self, item: RegionalRollbackWindow) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRollbackWindowValidator:
    """Runs every rule of a regional rollback window."""

    rules: list[RegionalRollbackWindowRule]

    def validate(self, item: RegionalRollbackWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalRollbackWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRollbackWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rollback_window_validator() -> RegionalRollbackWindowValidator:
    return RegionalRollbackWindowValidator(
        rules=[RegionalRollbackWindowCodeLengthRule(max_length=16), RegionalRollbackWindowRequiredModelIdRule(message="regional rollback window needs an entry"), RegionalRollbackWindowRequiredContactEmailRule(message="regional rollback window needs an entry")],
    )


class RegionalRollbackWindowStore(Protocol):
    """Keeps regional rollback windows by code."""

    def find(self, code: str) -> RegionalRollbackWindow | None: ...

    def save(self, item: RegionalRollbackWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRollbackWindow]: ...


@dataclass
class MemoryRegionalRollbackWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRollbackWindow]
    order: list[str]

    def find(self, code: str) -> RegionalRollbackWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRollbackWindow) -> None:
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

    def list(self) -> list[RegionalRollbackWindow]:
        out: list[RegionalRollbackWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_rollback_window_store() -> RegionalRollbackWindowStore:
    return MemoryRegionalRollbackWindowStore(items={}, order=[])


@dataclass
class CachedRegionalRollbackWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRollbackWindowStore
    entries: dict[str, RegionalRollbackWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRollbackWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRollbackWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRollbackWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRollbackWindow]:
        return self.inner.list()


def new_cached_regional_rollback_window_store(
    inner: MemoryRegionalRollbackWindowStore,
    ttl: int,
    clock: Clock,
) -> RegionalRollbackWindowStore:
    return CachedRegionalRollbackWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRollbackWindowQuery:
    """Selects regional rollback windows. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRollbackWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRollbackWindow]) -> list[RegionalRollbackWindow]:
        matched: list[RegionalRollbackWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_rollback_windows(
    store: RegionalRollbackWindowStore,
    query: RegionalRollbackWindowQuery,
) -> list[RegionalRollbackWindow]:
    return query.apply(store.list())


class RegionalRollbackWindowFactor(Protocol):
    """One step of the regional rollback window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalRollbackWindow, value: float) -> float: ...


@dataclass
class RoundingRegionalRollbackWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalRollbackWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalRollbackWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalRollbackWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleRegionalRollbackWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalRollbackWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalRollbackWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalRollbackWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalRollbackWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalRollbackWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalRollbackWindowFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: RegionalRollbackWindow, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class RegionalRollbackWindowEngine:
    """Runs the regional rollback window steps in order and keeps a trace of each."""

    steps: list[RegionalRollbackWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalRollbackWindow) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RegionalRollbackWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_rollback_window_engine(flags: Registry) -> RegionalRollbackWindowEngine:
    return RegionalRollbackWindowEngine(
        steps=[RoundingRegionalRollbackWindowAdjuster(step=0.5), FlaggedRegionalRollbackWindowAdjuster(flags=flags, flag="regional-rollback-window-weighted", percent=-0.7), TitleRegionalRollbackWindowAdjuster(factors={"central": 1.01, "north": 1.33}), PercentRegionalRollbackWindowAdjuster(percent=-15.4), TieredRegionalRollbackWindowAdjuster(bounds=[3067.0, 4554.0, 6609.0], rates=[1.15, 1.02, 0.89]), RegionalRollbackWindowFloorValueOffsetAdjuster(weight=1.27)],
        trace=[],
        floor=1.8,
        ceiling=38321.3,
    )


def regional_rollback_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57295.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57295.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_rollback_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-rollback-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_rollback_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_rollback_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_primary_training_run_budgets_for_window(items: list[PrimaryTrainingRunBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_regional_rollback_windows_from_budget(
    items: list[PrimaryTrainingRunBudget],
) -> list[RegionalRollbackWindow]:
    out: list[RegionalRollbackWindow] = []
    for item in items:
        derived = new_regional_rollback_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_regional_rollback_window(item: RegionalRollbackWindow) -> float:
    return pending_training_run_mapping_weight(4, True)
