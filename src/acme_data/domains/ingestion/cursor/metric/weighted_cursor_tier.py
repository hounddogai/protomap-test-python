"""Weighted cursor tiers: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.exception.batched_cursor_exception import classify_batched_cursor_exception
from acme_data.domains.ingestion.cursor.exception.manual_cursor_target import ManualCursorTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedCursorTierStatus(StrEnum):
    """Where a weighted cursor tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedCursorTier:
    """One weighted cursor tier, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    country: str
    created_at: int
    cost: float
    region: str
    feature_name: str
    priority: int
    status: WeightedCursorTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCursorTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedCursorTierStatus) -> bool:
        match self.status:
            case WeightedCursorTierStatus.OPEN:
                match next_:
                    case WeightedCursorTierStatus.IN_REVIEW | WeightedCursorTierStatus.RESOLVED:
                        return True
                return False
            case WeightedCursorTierStatus.IN_REVIEW:
                match next_:
                    case WeightedCursorTierStatus.RESOLVED:
                        return True
                return False
            case WeightedCursorTierStatus.RESOLVED:
                return next_ == WeightedCursorTierStatus.ARCHIVED
            case WeightedCursorTierStatus.REOPENED:
                return next_ == WeightedCursorTierStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedCursorTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cursor tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.priority) - self.cost, 2)

    def copy(self) -> WeightedCursorTier:
        return WeightedCursorTier(
            code=self.code,
            label=self.label,
            margin=self.margin,
            country=self.country,
            created_at=self.created_at,
            cost=self.cost,
            region=self.region,
            feature_name=self.feature_name,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_cursor_tier(code: str, label: str) -> WeightedCursorTier:
    """Starts a weighted cursor tier in status open."""
    return WeightedCursorTier(
        code=code,
        label=label,
        margin=0.0,
        country="",
        created_at=0,
        cost=0.0,
        region="",
        feature_name="",
        priority=0,
        status=WeightedCursorTierStatus.OPEN,
    )


class WeightedCursorTierRule(Protocol):
    """A rule a weighted cursor tier must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCursorTier) -> list[str]: ...


@dataclass
class WeightedCursorTierCountryLengthRule:
    max_length: int

    def check(self, item: WeightedCursorTier) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCursorTierCodePrefixRule:
    prefix: str

    def check(self, item: WeightedCursorTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedCursorTierRequiredCountryRule:
    message: str

    def check(self, item: WeightedCursorTier) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCursorTierCodeLengthRule:
    max_length: int

    def check(self, item: WeightedCursorTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCursorTierValidator:
    """Runs every rule of a weighted cursor tier."""

    rules: list[WeightedCursorTierRule]

    def validate(self, item: WeightedCursorTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCursorTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCursorTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cursor_tier_validator() -> WeightedCursorTierValidator:
    return WeightedCursorTierValidator(
        rules=[WeightedCursorTierCountryLengthRule(max_length=120), WeightedCursorTierCodePrefixRule(prefix="X"), WeightedCursorTierRequiredCountryRule(message="weighted cursor tier needs this field"), WeightedCursorTierCodeLengthRule(max_length=16)],
    )


class WeightedCursorTierStore(Protocol):
    """Keeps weighted cursor tiers by code."""

    def find(self, code: str) -> WeightedCursorTier | None: ...

    def save(self, item: WeightedCursorTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCursorTier]: ...


@dataclass
class MemoryWeightedCursorTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCursorTier]
    order: list[str]

    def find(self, code: str) -> WeightedCursorTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCursorTier) -> None:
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

    def list(self) -> list[WeightedCursorTier]:
        out: list[WeightedCursorTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cursor_tier_store() -> WeightedCursorTierStore:
    return MemoryWeightedCursorTierStore(items={}, order=[])


@dataclass
class CachedWeightedCursorTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCursorTierStore
    entries: dict[str, WeightedCursorTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCursorTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCursorTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCursorTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCursorTier]:
        return self.inner.list()


def new_cached_weighted_cursor_tier_store(
    inner: MemoryWeightedCursorTierStore,
    ttl: int,
    clock: Clock,
) -> WeightedCursorTierStore:
    return CachedWeightedCursorTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCursorTierQuery:
    """Selects weighted cursor tiers. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCursorTier) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCursorTier]) -> list[WeightedCursorTier]:
        matched: list[WeightedCursorTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cursor_tiers(
    store: WeightedCursorTierStore,
    query: WeightedCursorTierQuery,
) -> list[WeightedCursorTier]:
    return query.apply(store.list())


class WeightedCursorTierAdjuster(Protocol):
    """One step of the weighted cursor tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCursorTier, value: float) -> float: ...


@dataclass
class TieredWeightedCursorTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCursorTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedCursorTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCursorTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedCursorTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedCursorTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedCursorTierEngine:
    """Runs the weighted cursor tier steps in order and keeps a trace of each."""

    steps: list[WeightedCursorTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedCursorTier) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[WeightedCursorTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_cursor_tier_engine(flags: Registry) -> WeightedCursorTierEngine:
    return WeightedCursorTierEngine(
        steps=[TieredWeightedCursorTierAdjuster(bounds=[2783.0, 3424.0, 5614.0], rates=[0.95, 0.85, 0.93]), CapWeightedCursorTierAdjuster(cap=1956.0), FlaggedWeightedCursorTierAdjuster(flags=flags, flag="weighted-cursor-tier-weighted", percent=-8.5)],
        trace=[],
        floor=3.3,
        ceiling=54014.0,
    )


@dataclass
class WeightedCursorTierService:
    """Moves weighted cursor tiers through their life cycle and keeps a journal of what it did."""

    store: WeightedCursorTierStore
    validator: WeightedCursorTierValidator
    clock: Clock
    journal: list[str]
    engine: WeightedCursorTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCursorTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCursorTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_cursor_tier_service(
    store: WeightedCursorTierStore,
    clock: Clock,
    flags: Registry,
) -> WeightedCursorTierService:
    return WeightedCursorTierService(
        store=store,
        validator=default_weighted_cursor_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_cursor_tier_engine(flags),
    )


def weighted_cursor_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53201.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53201.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_cursor_tier(score: float) -> str:
    """Names the band a weighted cursor tier score falls in."""
    if score < 2.0:
        return "elevated"
    if score < 27.6:
        return "critical"
    if score < 42.5:
        return "high"
    if score < 70.5:
        return "ok"
    return "minimal"


def normalize_weighted_cursor_tier_code(code: str) -> str:
    """Puts a weighted cursor tier code in its canonical WCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCT-"):
        return clean
    return f"WCT-{clean.replace(' ', '-')}"


def probe_weighted_cursor_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cursor-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_cursor_targets_for_tier(items: list[ManualCursorTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_weighted_cursor_tiers_from_target(items: list[ManualCursorTarget]) -> list[WeightedCursorTier]:
    out: list[WeightedCursorTier] = []
    for item in items:
        derived = new_weighted_cursor_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_weighted_cursor_tier(item: WeightedCursorTier) -> str:
    return classify_batched_cursor_exception(item.projected_load())
