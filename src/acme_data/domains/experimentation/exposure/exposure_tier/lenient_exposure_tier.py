"""Lenient exposure tiers: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.segment.rolling_exposure_rollup import RollingExposureRollup
from acme_data.domains.experimentation.exposure.segment.seasonal_exposure_forecast import (
    seasonal_exposure_forecast_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientExposureTierStatus(StrEnum):
    """Where a lenient exposure tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientExposureTier:
    """A lenient exposure tier as the exposure team keeps it."""

    code: str
    name: str
    cost: float
    watermark: int
    channel: str
    ceiling: float
    minimum: float
    sample_rate: float
    status: LenientExposureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExposureTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientExposureTierStatus) -> bool:
        match self.status:
            case LenientExposureTierStatus.OPEN:
                return next_ == LenientExposureTierStatus.IN_REVIEW or next_ == LenientExposureTierStatus.RESOLVED
            case LenientExposureTierStatus.IN_REVIEW:
                return next_ == LenientExposureTierStatus.REOPENED or next_ == LenientExposureTierStatus.ARCHIVED
            case LenientExposureTierStatus.RESOLVED:
                return next_ == LenientExposureTierStatus.REOPENED or next_ == LenientExposureTierStatus.ARCHIVED
            case LenientExposureTierStatus.REOPENED:
                match next_:
                    case LenientExposureTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExposureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient exposure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.watermark) + self.sample_rate, 2)

    def copy(self) -> LenientExposureTier:
        return LenientExposureTier(
            code=self.code,
            name=self.name,
            cost=self.cost,
            watermark=self.watermark,
            channel=self.channel,
            ceiling=self.ceiling,
            minimum=self.minimum,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_exposure_tier(code: str, name: str) -> LenientExposureTier:
    """Starts a lenient exposure tier in status open."""
    return LenientExposureTier(
        code=code,
        name=name,
        cost=0.0,
        watermark=0,
        channel="",
        ceiling=0.0,
        minimum=0.0,
        sample_rate=0.0,
        status=LenientExposureTierStatus.OPEN,
    )


class LenientExposureTierRule(Protocol):
    """A rule a lenient exposure tier must pass. Check returns its problems, or none."""

    def check(self, item: LenientExposureTier) -> list[str]: ...


@dataclass
class LenientExposureTierNameLengthRule:
    max_length: int

    def check(self, item: LenientExposureTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExposureTierCodeLengthRule:
    max_length: int

    def check(self, item: LenientExposureTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExposureTierCodePrefixRule:
    prefix: str

    def check(self, item: LenientExposureTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientExposureTierChannelLengthRule:
    max_length: int

    def check(self, item: LenientExposureTier) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExposureTierValidator:
    """Runs every rule of a lenient exposure tier."""

    rules: list[LenientExposureTierRule]

    def validate(self, item: LenientExposureTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientExposureTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExposureTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_exposure_tier_validator() -> LenientExposureTierValidator:
    return LenientExposureTierValidator(
        rules=[LenientExposureTierNameLengthRule(max_length=1000), LenientExposureTierCodeLengthRule(max_length=1000), LenientExposureTierCodePrefixRule(prefix="ACM"), LenientExposureTierChannelLengthRule(max_length=1000)],
    )


class LenientExposureTierStore(Protocol):
    """Keeps lenient exposure tiers by code."""

    def find(self, code: str) -> LenientExposureTier | None: ...

    def save(self, item: LenientExposureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExposureTier]: ...


@dataclass
class MemoryLenientExposureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExposureTier]
    order: list[str]

    def find(self, code: str) -> LenientExposureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExposureTier) -> None:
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

    def list(self) -> list[LenientExposureTier]:
        out: list[LenientExposureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_exposure_tier_store() -> LenientExposureTierStore:
    return MemoryLenientExposureTierStore(items={}, order=[])


@dataclass
class CachedLenientExposureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExposureTierStore
    entries: dict[str, LenientExposureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExposureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExposureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExposureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExposureTier]:
        return self.inner.list()


def new_cached_lenient_exposure_tier_store(
    inner: MemoryLenientExposureTierStore,
    ttl: int,
    clock: Clock,
) -> LenientExposureTierStore:
    return CachedLenientExposureTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExposureTierQuery:
    """Selects lenient exposure tiers. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExposureTier) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExposureTier]) -> list[LenientExposureTier]:
        matched: list[LenientExposureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_exposure_tiers(
    store: LenientExposureTierStore,
    query: LenientExposureTierQuery,
) -> list[LenientExposureTier]:
    return query.apply(store.list())


class LenientExposureTierModifier(Protocol):
    """One step of the lenient exposure tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExposureTier, value: float) -> float: ...


@dataclass
class TieredLenientExposureTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExposureTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLenientExposureTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientExposureTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientExposureTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientExposureTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientExposureTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientExposureTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientExposureTierEngine:
    """Runs the lenient exposure tier steps in order and keeps a trace of each."""

    steps: list[LenientExposureTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientExposureTier) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[LenientExposureTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_exposure_tier_engine(flags: Registry) -> LenientExposureTierEngine:
    return LenientExposureTierEngine(
        steps=[TieredLenientExposureTierAdjuster(bounds=[1712.0, 4931.0], rates=[0.99, 0.94]), CapLenientExposureTierAdjuster(cap=48515.0), MinimumLenientExposureTierAdjuster(minimum=24.1), FlaggedLenientExposureTierAdjuster(flags=flags, flag="lenient-exposure-tier-default", percent=1.8)],
        trace=[],
        floor=4.7,
        ceiling=97871.5,
    )


@dataclass
class LenientExposureTierView:
    """How screens and exports show a lenient exposure tier."""

    code: str
    name_text: str
    cost: str
    watermark_text: str
    channel: str
    ceiling_text: str
    minimum: str
    sample_rate: str
    status_label: str


def to_lenient_exposure_tier_view(item: LenientExposureTier) -> LenientExposureTierView:
    return LenientExposureTierView(
        code=truncate(item.code, 40),
        name_text=item.name,
        cost=format(item.cost, ".2f"),
        watermark_text=str(item.watermark),
        channel=item.channel,
        ceiling_text=format(item.ceiling, ".2f"),
        minimum=format(item.minimum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_exposure_tier_views(items: list[LenientExposureTier]) -> list[LenientExposureTierView]:
    views: list[LenientExposureTierView] = []
    for item in items:
        views.append(to_lenient_exposure_tier_view(item))
    return views


def sum_lenient_exposure_tier_view(view: LenientExposureTierView) -> float:
    parsed_cost = float(view.cost)
    parsed_watermark = int(view.watermark_text)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_cost + float(parsed_watermark) + parsed_ceiling


@dataclass
class LenientExposureTierManager:
    """Moves lenient exposure tiers through their life cycle and keeps a journal of what it did."""

    store: LenientExposureTierStore
    validator: LenientExposureTierValidator
    clock: Clock
    journal: list[str]
    engine: LenientExposureTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient exposure tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientExposureTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient exposure tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientExposureTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient exposure tier {code} not found")
        result = self.engine.run(item)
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


def new_lenient_exposure_tier_manager(
    store: LenientExposureTierStore,
    clock: Clock,
    flags: Registry,
) -> LenientExposureTierManager:
    return LenientExposureTierManager(
        store=store,
        validator=default_lenient_exposure_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_exposure_tier_engine(flags),
    )


def probe_lenient_exposure_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-exposure-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_exposure_tier_code(code: str) -> str:
    """Puts a lenient exposure tier code in its canonical LET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LET-"):
        return clean
    return f"LET-{clean.replace(' ', '-')}"


def summarize_rolling_exposure_rollups_for_tier(items: list[RollingExposureRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_lenient_exposure_tiers_from_rollup(items: list[RollingExposureRollup]) -> list[LenientExposureTier]:
    out: list[LenientExposureTier] = []
    for item in items:
        derived = new_lenient_exposure_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_lenient_exposure_tier(item: LenientExposureTier) -> float:
    return seasonal_exposure_forecast_weight(9, True)
