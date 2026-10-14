"""Adaptive join path windows: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveJoinPathWindowStatus(StrEnum):
    """Where a adaptive join path window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveJoinPathWindow:
    """The record of a adaptive join path window and its current status."""

    code: str
    name: str
    expires_at: int
    window_days: int
    locale: str
    column: str
    pinned: bool
    revision: int
    status: AdaptiveJoinPathWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveJoinPathWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveJoinPathWindowStatus) -> bool:
        match self.status:
            case AdaptiveJoinPathWindowStatus.REQUESTED:
                return next_ == AdaptiveJoinPathWindowStatus.GRANTED
            case AdaptiveJoinPathWindowStatus.GRANTED:
                return next_ == AdaptiveJoinPathWindowStatus.REVOKED
            case AdaptiveJoinPathWindowStatus.REVOKED:
                return next_ == AdaptiveJoinPathWindowStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveJoinPathWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive join path window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.revision) + float(self.window_days), 2)

    def copy(self) -> AdaptiveJoinPathWindow:
        return AdaptiveJoinPathWindow(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            window_days=self.window_days,
            locale=self.locale,
            column=self.column,
            pinned=self.pinned,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_adaptive_join_path_window(code: str, name: str) -> AdaptiveJoinPathWindow:
    """Starts a adaptive join path window in status requested."""
    return AdaptiveJoinPathWindow(
        code=code,
        name=name,
        expires_at=0,
        window_days=0,
        locale="",
        column="",
        pinned=False,
        revision=0,
        status=AdaptiveJoinPathWindowStatus.REQUESTED,
    )


class AdaptiveJoinPathWindowRule(Protocol):
    """A rule a adaptive join path window must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveJoinPathWindow) -> list[str]: ...


@dataclass
class AdaptiveJoinPathWindowRevisionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveJoinPathWindow) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveJoinPathWindowNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveJoinPathWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveJoinPathWindowCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveJoinPathWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveJoinPathWindowAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: AdaptiveJoinPathWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is out of range"]
        return []


@dataclass
class AdaptiveJoinPathWindowPinnedGuardRule:
    limit: int

    def check(self, item: AdaptiveJoinPathWindow) -> list[str]:
        if item.pinned and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class AdaptiveJoinPathWindowLocaleLengthRule:
    max_length: int

    def check(self, item: AdaptiveJoinPathWindow) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveJoinPathWindowValidator:
    """Runs every rule of a adaptive join path window."""

    rules: list[AdaptiveJoinPathWindowRule]

    def validate(self, item: AdaptiveJoinPathWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveJoinPathWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveJoinPathWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_join_path_window_validator() -> AdaptiveJoinPathWindowValidator:
    return AdaptiveJoinPathWindowValidator(
        rules=[AdaptiveJoinPathWindowRevisionRangeRule(min=80, max=120), AdaptiveJoinPathWindowNameLengthRule(max_length=64), AdaptiveJoinPathWindowCodePrefixRule(prefix="Q"), AdaptiveJoinPathWindowAllowedLocaleRule(allowed=[]), AdaptiveJoinPathWindowPinnedGuardRule(limit=86400), AdaptiveJoinPathWindowLocaleLengthRule(max_length=32)],
    )


class AdaptiveJoinPathWindowStore(Protocol):
    """Keeps adaptive join path windows by code."""

    def find(self, code: str) -> AdaptiveJoinPathWindow | None: ...

    def save(self, item: AdaptiveJoinPathWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveJoinPathWindow]: ...


@dataclass
class MemoryAdaptiveJoinPathWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveJoinPathWindow]
    order: list[str]

    def find(self, code: str) -> AdaptiveJoinPathWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveJoinPathWindow) -> None:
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

    def list(self) -> list[AdaptiveJoinPathWindow]:
        out: list[AdaptiveJoinPathWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_join_path_window_store() -> AdaptiveJoinPathWindowStore:
    return MemoryAdaptiveJoinPathWindowStore(items={}, order=[])


@dataclass
class CachedAdaptiveJoinPathWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveJoinPathWindowStore
    entries: dict[str, AdaptiveJoinPathWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveJoinPathWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveJoinPathWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveJoinPathWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveJoinPathWindow]:
        return self.inner.list()


def new_cached_adaptive_join_path_window_store(
    inner: MemoryAdaptiveJoinPathWindowStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveJoinPathWindowStore:
    return CachedAdaptiveJoinPathWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveJoinPathWindowQuery:
    """Selects adaptive join path windows. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveJoinPathWindow) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveJoinPathWindow]) -> list[AdaptiveJoinPathWindow]:
        matched: list[AdaptiveJoinPathWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_join_path_windows(
    store: AdaptiveJoinPathWindowStore,
    query: AdaptiveJoinPathWindowQuery,
) -> list[AdaptiveJoinPathWindow]:
    return query.apply(store.list())


class AdaptiveJoinPathWindowAdjuster(Protocol):
    """One step of the adaptive join path window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveJoinPathWindow, value: float) -> float: ...


@dataclass
class RoundingAdaptiveJoinPathWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveJoinPathWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveJoinPathWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveJoinPathWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveJoinPathWindowExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: AdaptiveJoinPathWindow, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumAdaptiveJoinPathWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveJoinPathWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveJoinPathWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveJoinPathWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveJoinPathWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveJoinPathWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveJoinPathWindowEngine:
    """Runs the adaptive join path window steps in order and keeps a trace of each."""

    steps: list[AdaptiveJoinPathWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveJoinPathWindow) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveJoinPathWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_join_path_window_engine(flags: Registry) -> AdaptiveJoinPathWindowEngine:
    return AdaptiveJoinPathWindowEngine(
        steps=[RoundingAdaptiveJoinPathWindowAdjuster(step=5.0), TieredAdaptiveJoinPathWindowAdjuster(bounds=[2956.0, 6169.0, 8922.0, 9389.0], rates=[0.94, 1.05, 0.98, 0.81]), AdaptiveJoinPathWindowExpiresAtOffsetAdjuster(weight=0.52), MinimumAdaptiveJoinPathWindowAdjuster(minimum=26.1), FlaggedAdaptiveJoinPathWindowAdjuster(flags=flags, flag="adaptive-join-path-window-manual", percent=-2.9), PercentAdaptiveJoinPathWindowAdjuster(percent=-9.6)],
        trace=[],
        floor=0.7,
        ceiling=25175.6,
    )


@dataclass
class AdaptiveJoinPathWindowView:
    """How screens and exports show a adaptive join path window."""

    code_text: str
    name: str
    expires_at_text: str
    window_days: str
    locale_text: str
    column: str
    pinned: str
    revision: str
    status_label: str


def to_adaptive_join_path_window_view(item: AdaptiveJoinPathWindow) -> AdaptiveJoinPathWindowView:
    return AdaptiveJoinPathWindowView(
        code_text=item.code,
        name=item.name,
        expires_at_text=str(item.expires_at),
        window_days=str(item.window_days),
        locale_text=item.locale,
        column=item.column,
        pinned=f"{item.pinned}",
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_join_path_window_views(items: list[AdaptiveJoinPathWindow]) -> list[AdaptiveJoinPathWindowView]:
    views: list[AdaptiveJoinPathWindowView] = []
    for item in items:
        views.append(to_adaptive_join_path_window_view(item))
    return views


def sum_adaptive_join_path_window_view(view: AdaptiveJoinPathWindowView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_window_days = int(view.window_days)
    parsed_revision = int(view.revision)
    return float(parsed_expires_at) + float(parsed_window_days) + float(parsed_revision)


@dataclass
class AdaptiveJoinPathWindowService:
    """Moves adaptive join path windows through their life cycle and keeps a journal of what it did."""

    store: AdaptiveJoinPathWindowStore
    validator: AdaptiveJoinPathWindowValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveJoinPathWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path window {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveJoinPathWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveJoinPathWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_join_path_window_service(
    store: AdaptiveJoinPathWindowStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveJoinPathWindowService:
    return AdaptiveJoinPathWindowService(
        store=store,
        validator=default_adaptive_join_path_window_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_join_path_window_engine(flags),
    )


def adaptive_join_path_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54645.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54645.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_join_path_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_join_path_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_adaptive_join_path_window_code(code: str) -> str:
    """Puts a adaptive join path window code in its canonical AJPW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AJPW-"):
        return clean
    return f"AJPW-{clean.replace(' ', '-')}"
