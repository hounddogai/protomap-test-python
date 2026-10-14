"""Global expectation windows: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.profile_schedule.pending_profile_assignment import (
    normalize_pending_profile_assignment_code,
)
from acme_data.domains.quality.profile.profile_schedule.regional_profile_override import RegionalProfileOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class GlobalExpectationWindowStatus(StrEnum):
    """Where a global expectation window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalExpectationWindow:
    """A global expectation window as the expectation team keeps it."""

    code: str
    title: str
    channel: str
    amount: float
    margin: float
    unit: str
    label: str
    cost: float
    owner_team: str
    status: GlobalExpectationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExpectationWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalExpectationWindowStatus) -> bool:
        match self.status:
            case GlobalExpectationWindowStatus.CREATED:
                return next_ == GlobalExpectationWindowStatus.VALIDATED or next_ == GlobalExpectationWindowStatus.RETIRED
            case GlobalExpectationWindowStatus.VALIDATED:
                match next_:
                    case GlobalExpectationWindowStatus.PUBLISHED | GlobalExpectationWindowStatus.RETIRED:
                        return True
                return False
            case GlobalExpectationWindowStatus.PUBLISHED:
                match next_:
                    case GlobalExpectationWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExpectationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global expectation window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global expectation window'} {self.code}"

    def effective_total(self) -> float:
        return round(self.margin + self.cost, 2)

    def copy(self) -> GlobalExpectationWindow:
        return GlobalExpectationWindow(
            code=self.code,
            title=self.title,
            channel=self.channel,
            amount=self.amount,
            margin=self.margin,
            unit=self.unit,
            label=self.label,
            cost=self.cost,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_expectation_window(code: str, title: str) -> GlobalExpectationWindow:
    """Starts a global expectation window in status created."""
    return GlobalExpectationWindow(
        code=code,
        title=title,
        channel="",
        amount=0.0,
        margin=0.0,
        unit="",
        label="",
        cost=0.0,
        owner_team="",
        status=GlobalExpectationWindowStatus.CREATED,
    )


class GlobalExpectationWindowRule(Protocol):
    """A rule a global expectation window must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExpectationWindow) -> list[str]: ...


@dataclass
class GlobalExpectationWindowRequiredTitleRule:
    message: str

    def check(self, item: GlobalExpectationWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExpectationWindowAmountRangeRule:
    min: float
    max: float

    def check(self, item: GlobalExpectationWindow) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalExpectationWindowCodePrefixRule:
    prefix: str

    def check(self, item: GlobalExpectationWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalExpectationWindowValidator:
    """Runs every rule of a global expectation window."""

    rules: list[GlobalExpectationWindowRule]

    def validate(self, item: GlobalExpectationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalExpectationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExpectationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_expectation_window_validator() -> GlobalExpectationWindowValidator:
    return GlobalExpectationWindowValidator(
        rules=[GlobalExpectationWindowRequiredTitleRule(message="global expectation window needs a value"), GlobalExpectationWindowAmountRangeRule(min=1.5, max=479.7), GlobalExpectationWindowCodePrefixRule(prefix="Q")],
    )


class GlobalExpectationWindowStore(Protocol):
    """Keeps global expectation windows by code."""

    def find(self, code: str) -> GlobalExpectationWindow | None: ...

    def save(self, item: GlobalExpectationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExpectationWindow]: ...


@dataclass
class MemoryGlobalExpectationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExpectationWindow]
    order: list[str]

    def find(self, code: str) -> GlobalExpectationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExpectationWindow) -> None:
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

    def list(self) -> list[GlobalExpectationWindow]:
        out: list[GlobalExpectationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_expectation_window_store() -> GlobalExpectationWindowStore:
    return MemoryGlobalExpectationWindowStore(items={}, order=[])


@dataclass
class CachedGlobalExpectationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExpectationWindowStore
    entries: dict[str, GlobalExpectationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExpectationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExpectationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExpectationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExpectationWindow]:
        return self.inner.list()


def new_cached_global_expectation_window_store(
    inner: MemoryGlobalExpectationWindowStore,
    ttl: int,
    clock: Clock,
) -> GlobalExpectationWindowStore:
    return CachedGlobalExpectationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExpectationWindowQuery:
    """Selects global expectation windows. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExpectationWindow) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExpectationWindow]) -> list[GlobalExpectationWindow]:
        matched: list[GlobalExpectationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_expectation_windows(
    store: GlobalExpectationWindowStore,
    query: GlobalExpectationWindowQuery,
) -> list[GlobalExpectationWindow]:
    return query.apply(store.list())


class GlobalExpectationWindowStep(Protocol):
    """One step of the global expectation window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExpectationWindow, value: float) -> float: ...


@dataclass
class ChannelGlobalExpectationWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlobalExpectationWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalExpectationWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalExpectationWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalExpectationWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalExpectationWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalExpectationWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExpectationWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalExpectationWindowEngine:
    """Runs the global expectation window steps in order and keeps a trace of each."""

    steps: list[GlobalExpectationWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalExpectationWindow) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalExpectationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_expectation_window_engine(flags: Registry) -> GlobalExpectationWindowEngine:
    return GlobalExpectationWindowEngine(
        steps=[ChannelGlobalExpectationWindowAdjuster(factors={"north": 0.94}), TieredGlobalExpectationWindowAdjuster(bounds=[52.0, 583.0, 3344.0], rates=[1.07, 0.84, 1.15]), FlaggedGlobalExpectationWindowAdjuster(flags=flags, flag="global-expectation-window-weighted", percent=0.3), CapGlobalExpectationWindowAdjuster(cap=38435.0)],
        trace=[],
        floor=3.0,
        ceiling=2627.2,
    )


@dataclass
class GlobalExpectationWindowWorkflow:
    """Moves global expectation windows through their life cycle and keeps a journal of what it did."""

    store: GlobalExpectationWindowStore
    validator: GlobalExpectationWindowValidator
    clock: Clock
    journal: list[str]
    engine: GlobalExpectationWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global expectation window {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalExpectationWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global expectation window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalExpectationWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global expectation window {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_expectation_window_workflow(
    store: GlobalExpectationWindowStore,
    clock: Clock,
    flags: Registry,
) -> GlobalExpectationWindowWorkflow:
    return GlobalExpectationWindowWorkflow(
        store=store,
        validator=default_global_expectation_window_validator(),
        clock=clock,
        journal=[],
        engine=default_global_expectation_window_engine(flags),
    )


def normalize_global_expectation_window_code(code: str) -> str:
    """Puts a global expectation window code in its canonical GEW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEW-"):
        return clean
    return f"GEW-{clean.replace(' ', '-')}"


def merge_global_expectation_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_expectation_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_global_expectation_window(score: float) -> str:
    """Names the band a global expectation window score falls in."""
    if score < 9.5:
        return "low"
    if score < 63.6:
        return "critical"
    if score < 94.1:
        return "ok"
    return "minimal"


def summarize_regional_profile_overrides_for_window(items: list[RegionalProfileOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_global_expectation_windows_from_override(
    items: list[RegionalProfileOverride],
) -> list[GlobalExpectationWindow]:
    out: list[GlobalExpectationWindow] = []
    for item in items:
        derived = new_global_expectation_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_global_expectation_window(item: GlobalExpectationWindow) -> str:
    return normalize_pending_profile_assignment_code(item.code)
