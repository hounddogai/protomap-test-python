"""Cursor tiers: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.policy.throttle_ledger import classify_throttle_ledger
from acme_data.domains.ingestion.throttle.policy.throttle_policy import ThrottlePolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CursorTierStatus(StrEnum):
    """Where a cursor tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CursorTier:
    """One cursor tier, with what the planners need to act on it."""

    code: str
    name: str
    maximum: float
    ratio: float
    discount: float
    timezone: str
    pinned: bool
    status: CursorTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CursorTierStatus) -> bool:
        match self.status:
            case CursorTierStatus.IDLE:
                return next_ == CursorTierStatus.STOPPED
            case CursorTierStatus.WARMING:
                return next_ == CursorTierStatus.DRAINING or next_ == CursorTierStatus.STOPPED
            case CursorTierStatus.READY:
                match next_:
                    case CursorTierStatus.STOPPED:
                        return True
                return False
            case CursorTierStatus.DRAINING:
                return next_ == CursorTierStatus.STOPPED
        return False

    def move_to(self, next_: CursorTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.maximum - self.discount, 2)

    def copy(self) -> CursorTier:
        return CursorTier(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            ratio=self.ratio,
            discount=self.discount,
            timezone=self.timezone,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_tier(code: str, name: str) -> CursorTier:
    """Starts a cursor tier in status idle."""
    return CursorTier(
        code=code,
        name=name,
        maximum=0.0,
        ratio=0.0,
        discount=0.0,
        timezone="",
        pinned=False,
        status=CursorTierStatus.IDLE,
    )


class CursorTierRule(Protocol):
    """A rule a cursor tier must pass. Check returns its problems, or none."""

    def check(self, item: CursorTier) -> list[str]: ...


@dataclass
class CursorTierRequiredCodeRule:
    message: str

    def check(self, item: CursorTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorTierRatioRangeRule:
    min: float
    max: float

    def check(self, item: CursorTier) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorTierAllowedNameRule:
    allowed: list[str]

    def check(self, item: CursorTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class CursorTierPinnedGuardRule:
    limit: float

    def check(self, item: CursorTier) -> list[str]:
        if item.pinned and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CursorTierValidator:
    """Runs every rule of a cursor tier."""

    rules: list[CursorTierRule]

    def validate(self, item: CursorTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_tier_validator() -> CursorTierValidator:
    return CursorTierValidator(
        rules=[CursorTierRequiredCodeRule(message="cursor tier needs a value"), CursorTierRatioRangeRule(min=6.4, max=3954.1), CursorTierAllowedNameRule(allowed=["lenient", "adaptive", "strict"]), CursorTierPinnedGuardRule(limit=1.7)],
    )


class CursorTierStore(Protocol):
    """Keeps cursor tiers by code."""

    def find(self, code: str) -> CursorTier | None: ...

    def save(self, item: CursorTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorTier]: ...


@dataclass
class MemoryCursorTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorTier]
    order: list[str]

    def find(self, code: str) -> CursorTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorTier) -> None:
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

    def list(self) -> list[CursorTier]:
        out: list[CursorTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_tier_store() -> CursorTierStore:
    return MemoryCursorTierStore(items={}, order=[])


@dataclass
class CachedCursorTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorTierStore
    entries: dict[str, CursorTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorTier]:
        return self.inner.list()


def new_cached_cursor_tier_store(inner: MemoryCursorTierStore, ttl: int, clock: Clock) -> CursorTierStore:
    return CachedCursorTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorTierQuery:
    """Selects cursor tiers. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorTier]) -> list[CursorTier]:
        matched: list[CursorTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_tiers(store: CursorTierStore, query: CursorTierQuery) -> list[CursorTier]:
    return query.apply(store.list())


class CursorTierModifier(Protocol):
    """One step of the cursor tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorTier, value: float) -> float: ...


@dataclass
class CursorTierMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: CursorTier, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TieredCursorTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCursorTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCursorTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCursorTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorTierEngine:
    """Runs the cursor tier steps in order and keeps a trace of each."""

    steps: list[CursorTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CursorTier) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cursor_tier_engine(flags: Registry) -> CursorTierEngine:
    return CursorTierEngine(
        steps=[CursorTierMaximumOffsetAdjuster(weight=1.77), TieredCursorTierAdjuster(bounds=[3096.0, 3217.0, 3414.0, 5764.0], rates=[0.82, 1.04, 1.04, 0.97]), PercentCursorTierAdjuster(percent=20.0), FlaggedCursorTierAdjuster(flags=flags, flag="cursor-tier-tiered", percent=4.4), CapCursorTierAdjuster(cap=33591.0)],
        trace=[],
        floor=3.6,
        ceiling=63962.7,
    )


@dataclass
class CursorTierView:
    """How screens and exports show a cursor tier."""

    code: str
    name: str
    maximum_text: str
    ratio_text: str
    discount: str
    timezone_text: str
    pinned_text: str
    status_label: str


def to_cursor_tier_view(item: CursorTier) -> CursorTierView:
    return CursorTierView(
        code=item.code,
        name=item.name,
        maximum_text=format(item.maximum, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        discount=format(item.discount, ".2f"),
        timezone_text=item.timezone,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_cursor_tier_views(items: list[CursorTier]) -> list[CursorTierView]:
    views: list[CursorTierView] = []
    for item in items:
        views.append(to_cursor_tier_view(item))
    return views


def sum_cursor_tier_view(view: CursorTierView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_ratio = float(view.ratio_text)
    parsed_discount = float(view.discount)
    return parsed_maximum + parsed_ratio + parsed_discount


@dataclass
class CursorTierDesk:
    """Moves cursor tiers through their life cycle and keeps a journal of what it did."""

    store: CursorTierStore
    validator: CursorTierValidator
    clock: Clock
    journal: list[str]
    engine: CursorTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorTierStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorTierStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor tier {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_cursor_tier_desk(store: CursorTierStore, clock: Clock, flags: Registry) -> CursorTierDesk:
    return CursorTierDesk(
        store=store,
        validator=default_cursor_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_tier_engine(flags),
    )


def merge_cursor_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cursor_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_throttle_policies_for_tier(items: list[ThrottlePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_cursor_tiers_from_policy(items: list[ThrottlePolicy]) -> list[CursorTier]:
    out: list[CursorTier] = []
    for item in items:
        derived = new_cursor_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_cursor_tier(item: CursorTier) -> str:
    return classify_throttle_ledger(item.adjusted_total())
