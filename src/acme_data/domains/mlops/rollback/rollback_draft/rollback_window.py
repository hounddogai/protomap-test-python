"""Rollback windows: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.global_view_quota.adaptive_feature_view_draft import (
    AdaptiveFeatureViewDraft,
)
from acme_data.domains.mlops.feature_view.global_view_quota.pending_feature_view_record import (
    classify_pending_feature_view_record,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollbackWindowStatus(StrEnum):
    """Where a rollback window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollbackWindow:
    """A rollback window as the rollback team keeps it."""

    code: str
    label: str
    phone: str
    duration_minutes: int
    budget: float
    status: RollbackWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackWindowStatus) -> bool:
        match self.status:
            case RollbackWindowStatus.REQUESTED:
                match next_:
                    case RollbackWindowStatus.GRANTED | RollbackWindowStatus.EXPIRED:
                        return True
                return False
            case RollbackWindowStatus.GRANTED:
                return next_ == RollbackWindowStatus.REVOKED or next_ == RollbackWindowStatus.EXPIRED
            case RollbackWindowStatus.REVOKED:
                match next_:
                    case RollbackWindowStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rollback window'} {self.code}"

    def net_volume(self) -> float:
        return round(self.budget - float(self.duration_minutes), 2)

    def copy(self) -> RollbackWindow:
        return RollbackWindow(
            code=self.code,
            label=self.label,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_window(code: str, label: str) -> RollbackWindow:
    """Starts a rollback window in status requested."""
    return RollbackWindow(
        code=code,
        label=label,
        phone="",
        duration_minutes=0,
        budget=0.0,
        status=RollbackWindowStatus.REQUESTED,
    )


class RollbackWindowRule(Protocol):
    """A rule a rollback window must pass. Check returns its problems, or none."""

    def check(self, item: RollbackWindow) -> list[str]: ...


@dataclass
class RollbackWindowRequiredCodeRule:
    message: str

    def check(self, item: RollbackWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackWindowRequiredLabelRule:
    message: str

    def check(self, item: RollbackWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackWindowCodeLengthRule:
    max_length: int

    def check(self, item: RollbackWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackWindowRequiredPhoneRule:
    message: str

    def check(self, item: RollbackWindow) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackWindowLabelLengthRule:
    max_length: int

    def check(self, item: RollbackWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackWindowValidator:
    """Runs every rule of a rollback window."""

    rules: list[RollbackWindowRule]

    def validate(self, item: RollbackWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_window_validator() -> RollbackWindowValidator:
    return RollbackWindowValidator(
        rules=[RollbackWindowRequiredCodeRule(message="rollback window needs this field"), RollbackWindowRequiredLabelRule(message="rollback window needs an entry"), RollbackWindowCodeLengthRule(max_length=32), RollbackWindowRequiredPhoneRule(message="rollback window needs an entry"), RollbackWindowLabelLengthRule(max_length=1000)],
    )


class RollbackWindowStore(Protocol):
    """Keeps rollback windows by code."""

    def find(self, code: str) -> RollbackWindow | None: ...

    def save(self, item: RollbackWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackWindow]: ...


@dataclass
class MemoryRollbackWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackWindow]
    order: list[str]

    def find(self, code: str) -> RollbackWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackWindow) -> None:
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

    def list(self) -> list[RollbackWindow]:
        out: list[RollbackWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_window_store() -> RollbackWindowStore:
    return MemoryRollbackWindowStore(items={}, order=[])


@dataclass
class CachedRollbackWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackWindowStore
    entries: dict[str, RollbackWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackWindow]:
        return self.inner.list()


def new_cached_rollback_window_store(
    inner: MemoryRollbackWindowStore,
    ttl: int,
    clock: Clock,
) -> RollbackWindowStore:
    return CachedRollbackWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackWindowQuery:
    """Selects rollback windows. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackWindow]) -> list[RollbackWindow]:
        matched: list[RollbackWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_windows(store: RollbackWindowStore, query: RollbackWindowQuery) -> list[RollbackWindow]:
    return query.apply(store.list())


class RollbackWindowModifier(Protocol):
    """One step of the rollback window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackWindow, value: float) -> float: ...


@dataclass
class MinimumRollbackWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollbackWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelRollbackWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollbackWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollbackWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackWindowEngine:
    """Runs the rollback window steps in order and keeps a trace of each."""

    steps: list[RollbackWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackWindow) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[RollbackWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_window_engine() -> RollbackWindowEngine:
    return RollbackWindowEngine(
        steps=[MinimumRollbackWindowAdjuster(minimum=7.5), TieredRollbackWindowAdjuster(bounds=[88.0, 2467.0, 5139.0, 9498.0], rates=[1.11, 1.11, 1.12, 0.81]), LabelRollbackWindowAdjuster(factors={"online": 0.85}), PercentRollbackWindowAdjuster(percent=-11.9)],
        trace=[],
        floor=4.3,
        ceiling=25604.7,
    )


@dataclass
class RollbackWindowView:
    """How screens and exports show a rollback window."""

    code: str
    label: str
    phone: str
    duration_minutes: str
    budget: str
    status_label: str


def to_rollback_window_view(item: RollbackWindow) -> RollbackWindowView:
    return RollbackWindowView(
        code=item.code,
        label=item.label,
        phone=item.phone,
        duration_minutes=str(item.duration_minutes),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_window_views(items: list[RollbackWindow]) -> list[RollbackWindowView]:
    views: list[RollbackWindowView] = []
    for item in items:
        views.append(to_rollback_window_view(item))
    return views


def sum_rollback_window_view(view: RollbackWindowView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_budget = float(view.budget)
    return float(parsed_duration_minutes) + parsed_budget


def probe_rollback_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rollback_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rollback_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_adaptive_feature_view_drafts_for_window(items: list[AdaptiveFeatureViewDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_rollback_windows_from_draft(items: list[AdaptiveFeatureViewDraft]) -> list[RollbackWindow]:
    out: list[RollbackWindow] = []
    for item in items:
        derived = new_rollback_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_rollback_window(item: RollbackWindow) -> str:
    return classify_pending_feature_view_record(item.net_volume())
