"""Seasonal purpose tiers: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.draft.purpose_threshold import (
    PurposeThreshold,
    normalize_purpose_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class SeasonalPurposeTierStatus(StrEnum):
    """Where a seasonal purpose tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalPurposeTier:
    """The record of a seasonal purpose tier and its current status."""

    code: str
    title: str
    priority: int
    partition: str
    archived: bool
    sample_rate: float
    discount: float
    margin: float
    model_id: str
    external_ref: str
    pinned: bool
    status: SeasonalPurposeTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPurposeTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalPurposeTierStatus) -> bool:
        match self.status:
            case SeasonalPurposeTierStatus.IDLE:
                return next_ == SeasonalPurposeTierStatus.DRAINING
            case SeasonalPurposeTierStatus.WARMING:
                return next_ == SeasonalPurposeTierStatus.DRAINING or next_ == SeasonalPurposeTierStatus.STOPPED
            case SeasonalPurposeTierStatus.READY:
                return next_ == SeasonalPurposeTierStatus.DRAINING or next_ == SeasonalPurposeTierStatus.STOPPED
            case SeasonalPurposeTierStatus.DRAINING:
                return next_ == SeasonalPurposeTierStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalPurposeTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal purpose tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(self.margin - float(self.priority), 2)

    def copy(self) -> SeasonalPurposeTier:
        return SeasonalPurposeTier(
            code=self.code,
            title=self.title,
            priority=self.priority,
            partition=self.partition,
            archived=self.archived,
            sample_rate=self.sample_rate,
            discount=self.discount,
            margin=self.margin,
            model_id=self.model_id,
            external_ref=self.external_ref,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_purpose_tier(code: str, title: str) -> SeasonalPurposeTier:
    """Starts a seasonal purpose tier in status idle."""
    return SeasonalPurposeTier(
        code=code,
        title=title,
        priority=0,
        partition="",
        archived=False,
        sample_rate=0.0,
        discount=0.0,
        margin=0.0,
        model_id="",
        external_ref="",
        pinned=False,
        status=SeasonalPurposeTierStatus.IDLE,
    )


class SeasonalPurposeTierRule(Protocol):
    """A rule a seasonal purpose tier must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalPurposeTier) -> list[str]: ...


@dataclass
class SeasonalPurposeTierDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalPurposeTier) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class SeasonalPurposeTierCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalPurposeTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPurposeTierRequiredModelIdRule:
    message: str

    def check(self, item: SeasonalPurposeTier) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalPurposeTierRequiredCodeRule:
    message: str

    def check(self, item: SeasonalPurposeTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalPurposeTierTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalPurposeTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPurposeTierValidator:
    """Runs every rule of a seasonal purpose tier."""

    rules: list[SeasonalPurposeTierRule]

    def validate(self, item: SeasonalPurposeTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalPurposeTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalPurposeTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_purpose_tier_validator() -> SeasonalPurposeTierValidator:
    return SeasonalPurposeTierValidator(
        rules=[SeasonalPurposeTierDiscountRangeRule(min=3.4, max=1752.3), SeasonalPurposeTierCodeLengthRule(max_length=16), SeasonalPurposeTierRequiredModelIdRule(message="seasonal purpose tier needs a value"), SeasonalPurposeTierRequiredCodeRule(message="seasonal purpose tier needs a value"), SeasonalPurposeTierTitleLengthRule(max_length=86400)],
    )


class SeasonalPurposeTierStore(Protocol):
    """Keeps seasonal purpose tiers by code."""

    def find(self, code: str) -> SeasonalPurposeTier | None: ...

    def save(self, item: SeasonalPurposeTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalPurposeTier]: ...


@dataclass
class MemorySeasonalPurposeTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalPurposeTier]
    order: list[str]

    def find(self, code: str) -> SeasonalPurposeTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalPurposeTier) -> None:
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

    def list(self) -> list[SeasonalPurposeTier]:
        out: list[SeasonalPurposeTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_purpose_tier_store() -> SeasonalPurposeTierStore:
    return MemorySeasonalPurposeTierStore(items={}, order=[])


@dataclass
class CachedSeasonalPurposeTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalPurposeTierStore
    entries: dict[str, SeasonalPurposeTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalPurposeTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalPurposeTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalPurposeTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalPurposeTier]:
        return self.inner.list()


def new_cached_seasonal_purpose_tier_store(
    inner: MemorySeasonalPurposeTierStore,
    ttl: int,
    clock: Clock,
) -> SeasonalPurposeTierStore:
    return CachedSeasonalPurposeTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalPurposeTierQuery:
    """Selects seasonal purpose tiers. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalPurposeTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalPurposeTier]) -> list[SeasonalPurposeTier]:
        matched: list[SeasonalPurposeTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_purpose_tiers(
    store: SeasonalPurposeTierStore,
    query: SeasonalPurposeTierQuery,
) -> list[SeasonalPurposeTier]:
    return query.apply(store.list())


class SeasonalPurposeTierModifier(Protocol):
    """One step of the seasonal purpose tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalPurposeTier, value: float) -> float: ...


@dataclass
class FlaggedSeasonalPurposeTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalPurposeTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSeasonalPurposeTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalPurposeTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalPurposeTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalPurposeTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalPurposeTierSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: SeasonalPurposeTier, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredSeasonalPurposeTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalPurposeTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalPurposeTierEngine:
    """Runs the seasonal purpose tier steps in order and keeps a trace of each."""

    steps: list[SeasonalPurposeTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalPurposeTier) -> float:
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

    def evaluate_all(self, items: list[SeasonalPurposeTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_purpose_tier_engine(flags: Registry) -> SeasonalPurposeTierEngine:
    return SeasonalPurposeTierEngine(
        steps=[FlaggedSeasonalPurposeTierAdjuster(flags=flags, flag="seasonal-purpose-tier-lenient", percent=4.6), TitleSeasonalPurposeTierAdjuster(factors={"north": 0.92, "east": 1.27}), CapSeasonalPurposeTierAdjuster(cap=15792.0), SeasonalPurposeTierSampleRateOffsetAdjuster(weight=1.62), TieredSeasonalPurposeTierAdjuster(bounds=[167.0, 1517.0, 6336.0], rates=[0.83, 0.84, 0.98])],
        trace=[],
        floor=1.7,
        ceiling=51954.3,
    )


@dataclass
class SeasonalPurposeTierView:
    """How screens and exports show a seasonal purpose tier."""

    code_text: str
    title: str
    priority_text: str
    partition: str
    archived: str
    sample_rate: str
    discount: str
    margin: str
    model_id: str
    external_ref: str
    pinned_text: str
    status_label: str


def to_seasonal_purpose_tier_view(item: SeasonalPurposeTier) -> SeasonalPurposeTierView:
    return SeasonalPurposeTierView(
        code_text=item.code,
        title=item.title,
        priority_text=str(item.priority),
        partition=item.partition,
        archived=f"{item.archived}",
        sample_rate=format(item.sample_rate, ".2f"),
        discount=format(item.discount, ".2f"),
        margin=format(item.margin, ".2f"),
        model_id=truncate(item.model_id, 64),
        external_ref=item.external_ref,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_purpose_tier_views(items: list[SeasonalPurposeTier]) -> list[SeasonalPurposeTierView]:
    views: list[SeasonalPurposeTierView] = []
    for item in items:
        views.append(to_seasonal_purpose_tier_view(item))
    return views


def sum_seasonal_purpose_tier_view(view: SeasonalPurposeTierView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_discount = float(view.discount)
    return float(parsed_priority) + parsed_sample_rate + parsed_discount


@dataclass
class SeasonalPurposeTierService:
    """Moves seasonal purpose tiers through their life cycle and keeps a journal of what it did."""

    store: SeasonalPurposeTierStore
    validator: SeasonalPurposeTierValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalPurposeTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalPurposeTierStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalPurposeTierStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose tier {code} not found")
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


def new_seasonal_purpose_tier_service(
    store: SeasonalPurposeTierStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalPurposeTierService:
    return SeasonalPurposeTierService(
        store=store,
        validator=default_seasonal_purpose_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_purpose_tier_engine(flags),
    )


def seasonal_purpose_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_seasonal_purpose_tier(score: float) -> str:
    """Names the band a seasonal purpose tier score falls in."""
    if score < 1.1:
        return "elevated"
    if score < 4.3:
        return "critical"
    return "high"


def merge_seasonal_purpose_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_purpose_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60296.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60296.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_purpose_thresholds_for_tier(items: list[PurposeThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_seasonal_purpose_tiers_from_threshold(items: list[PurposeThreshold]) -> list[SeasonalPurposeTier]:
    out: list[SeasonalPurposeTier] = []
    for item in items:
        derived = new_seasonal_purpose_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_seasonal_purpose_tier(item: SeasonalPurposeTier) -> str:
    return normalize_purpose_threshold_code(item.code)
