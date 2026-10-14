"""Global join path rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_rollup.join_path_bundle import normalize_join_path_bundle_code
from acme_data.domains.semantic.join_path.path_rollup.tiered_join_path_reservation import TieredJoinPathReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalJoinPathRollupStatus(StrEnum):
    """Where a global join path rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalJoinPathRollup:
    """One global join path rollup, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    grace_days: int
    maximum: float
    accuracy: float
    column: str
    duration_minutes: int
    region: str
    status: GlobalJoinPathRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalJoinPathRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalJoinPathRollupStatus) -> bool:
        match self.status:
            case GlobalJoinPathRollupStatus.PROPOSED:
                match next_:
                    case GlobalJoinPathRollupStatus.REJECTED | GlobalJoinPathRollupStatus.WITHDRAWN:
                        return True
                return False
            case GlobalJoinPathRollupStatus.APPROVED:
                match next_:
                    case GlobalJoinPathRollupStatus.REJECTED:
                        return True
                return False
            case GlobalJoinPathRollupStatus.REJECTED:
                return next_ == GlobalJoinPathRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalJoinPathRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global join path rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.grace_days) - self.maximum, 2)

    def copy(self) -> GlobalJoinPathRollup:
        return GlobalJoinPathRollup(
            code=self.code,
            label=self.label,
            channel=self.channel,
            grace_days=self.grace_days,
            maximum=self.maximum,
            accuracy=self.accuracy,
            column=self.column,
            duration_minutes=self.duration_minutes,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_join_path_rollup(code: str, label: str) -> GlobalJoinPathRollup:
    """Starts a global join path rollup in status proposed."""
    return GlobalJoinPathRollup(
        code=code,
        label=label,
        channel="",
        grace_days=0,
        maximum=0.0,
        accuracy=0.0,
        column="",
        duration_minutes=0,
        region="",
        status=GlobalJoinPathRollupStatus.PROPOSED,
    )


class GlobalJoinPathRollupRule(Protocol):
    """A rule a global join path rollup must pass. Check returns its problems, or none."""

    def check(self, item: GlobalJoinPathRollup) -> list[str]: ...


@dataclass
class GlobalJoinPathRollupDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GlobalJoinPathRollup) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class GlobalJoinPathRollupRequiredChannelRule:
    message: str

    def check(self, item: GlobalJoinPathRollup) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalJoinPathRollupGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: GlobalJoinPathRollup) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalJoinPathRollupValidator:
    """Runs every rule of a global join path rollup."""

    rules: list[GlobalJoinPathRollupRule]

    def validate(self, item: GlobalJoinPathRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalJoinPathRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalJoinPathRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_join_path_rollup_validator() -> GlobalJoinPathRollupValidator:
    return GlobalJoinPathRollupValidator(
        rules=[GlobalJoinPathRollupDurationMinutesRangeRule(min=80, max=120), GlobalJoinPathRollupRequiredChannelRule(message="global join path rollup needs a value"), GlobalJoinPathRollupGraceDaysRangeRule(min=64, max=1000)],
    )


class GlobalJoinPathRollupStore(Protocol):
    """Keeps global join path rollups by code."""

    def find(self, code: str) -> GlobalJoinPathRollup | None: ...

    def save(self, item: GlobalJoinPathRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalJoinPathRollup]: ...


@dataclass
class MemoryGlobalJoinPathRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalJoinPathRollup]
    order: list[str]

    def find(self, code: str) -> GlobalJoinPathRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalJoinPathRollup) -> None:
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

    def list(self) -> list[GlobalJoinPathRollup]:
        out: list[GlobalJoinPathRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_join_path_rollup_store() -> GlobalJoinPathRollupStore:
    return MemoryGlobalJoinPathRollupStore(items={}, order=[])


@dataclass
class CachedGlobalJoinPathRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalJoinPathRollupStore
    entries: dict[str, GlobalJoinPathRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalJoinPathRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalJoinPathRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalJoinPathRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalJoinPathRollup]:
        return self.inner.list()


def new_cached_global_join_path_rollup_store(
    inner: MemoryGlobalJoinPathRollupStore,
    ttl: int,
    clock: Clock,
) -> GlobalJoinPathRollupStore:
    return CachedGlobalJoinPathRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalJoinPathRollupQuery:
    """Selects global join path rollups. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalJoinPathRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalJoinPathRollup]) -> list[GlobalJoinPathRollup]:
        matched: list[GlobalJoinPathRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_join_path_rollups(
    store: GlobalJoinPathRollupStore,
    query: GlobalJoinPathRollupQuery,
) -> list[GlobalJoinPathRollup]:
    return query.apply(store.list())


class GlobalJoinPathRollupStep(Protocol):
    """One step of the global join path rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalJoinPathRollup, value: float) -> float: ...


@dataclass
class TieredGlobalJoinPathRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalJoinPathRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalJoinPathRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalJoinPathRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalJoinPathRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalJoinPathRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalJoinPathRollupEngine:
    """Runs the global join path rollup steps in order and keeps a trace of each."""

    steps: list[GlobalJoinPathRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalJoinPathRollup) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalJoinPathRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_join_path_rollup_engine() -> GlobalJoinPathRollupEngine:
    return GlobalJoinPathRollupEngine(
        steps=[TieredGlobalJoinPathRollupAdjuster(bounds=[3339.0, 7726.0, 8895.0, 8954.0], rates=[0.89, 0.88, 1.13, 0.92]), MinimumGlobalJoinPathRollupAdjuster(minimum=49.8), PercentGlobalJoinPathRollupAdjuster(percent=9.1)],
        trace=[],
        floor=1.2,
        ceiling=39107.7,
    )


@dataclass
class GlobalJoinPathRollupView:
    """How screens and exports show a global join path rollup."""

    code_text: str
    label: str
    channel_text: str
    grace_days: str
    maximum_text: str
    accuracy_text: str
    column: str
    duration_minutes: str
    region: str
    status_label: str


def to_global_join_path_rollup_view(item: GlobalJoinPathRollup) -> GlobalJoinPathRollupView:
    return GlobalJoinPathRollupView(
        code_text=truncate(item.code, 120),
        label=item.label,
        channel_text=truncate(item.channel, 64),
        grace_days=str(item.grace_days),
        maximum_text=format(item.maximum, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        column=truncate(item.column, 40),
        duration_minutes=str(item.duration_minutes),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_global_join_path_rollup_views(items: list[GlobalJoinPathRollup]) -> list[GlobalJoinPathRollupView]:
    views: list[GlobalJoinPathRollupView] = []
    for item in items:
        views.append(to_global_join_path_rollup_view(item))
    return views


def sum_global_join_path_rollup_view(view: GlobalJoinPathRollupView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_maximum = float(view.maximum_text)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_grace_days) + parsed_maximum + parsed_accuracy


@dataclass
class GlobalJoinPathRollupService:
    """Moves global join path rollups through their life cycle and keeps a journal of what it did."""

    store: GlobalJoinPathRollupStore
    validator: GlobalJoinPathRollupValidator
    clock: Clock
    journal: list[str]
    engine: GlobalJoinPathRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global join path rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalJoinPathRollupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global join path rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalJoinPathRollupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global join path rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_global_join_path_rollup_service(
    store: GlobalJoinPathRollupStore,
    clock: Clock,
) -> GlobalJoinPathRollupService:
    return GlobalJoinPathRollupService(
        store=store,
        validator=default_global_join_path_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_global_join_path_rollup_engine(),
    )


def global_join_path_rollup_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_global_join_path_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_join_path_reservations_for_rollup(items: list[TieredJoinPathReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_global_join_path_rollups_from_reservation(
    items: list[TieredJoinPathReservation],
) -> list[GlobalJoinPathRollup]:
    out: list[GlobalJoinPathRollup] = []
    for item in items:
        derived = new_global_join_path_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_global_join_path_rollup(item: GlobalJoinPathRollup) -> str:
    return normalize_join_path_bundle_code(item.code)
