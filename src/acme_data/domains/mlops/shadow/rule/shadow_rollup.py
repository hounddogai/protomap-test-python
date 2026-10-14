"""Shadow rollups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ShadowRollupStatus(StrEnum):
    """Where a shadow rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ShadowRollup:
    """One shadow rollup, with what the planners need to act on it."""

    code: str
    title: str
    segment: str
    checksum: str
    cost: float
    external_ref: str
    amount: float
    sample_rate: float
    window_days: int
    weight: float
    status: ShadowRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowRollupStatus) -> bool:
        match self.status:
            case ShadowRollupStatus.REQUESTED:
                match next_:
                    case ShadowRollupStatus.GRANTED | ShadowRollupStatus.REVOKED:
                        return True
                return False
            case ShadowRollupStatus.GRANTED:
                return next_ == ShadowRollupStatus.REVOKED
            case ShadowRollupStatus.REVOKED:
                match next_:
                    case ShadowRollupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.amount - self.cost, 2)

    def copy(self) -> ShadowRollup:
        return ShadowRollup(
            code=self.code,
            title=self.title,
            segment=self.segment,
            checksum=self.checksum,
            cost=self.cost,
            external_ref=self.external_ref,
            amount=self.amount,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_shadow_rollup(code: str, title: str) -> ShadowRollup:
    """Starts a shadow rollup in status requested."""
    return ShadowRollup(
        code=code,
        title=title,
        segment="",
        checksum="",
        cost=0.0,
        external_ref="",
        amount=0.0,
        sample_rate=0.0,
        window_days=0,
        weight=0.0,
        status=ShadowRollupStatus.REQUESTED,
    )


class ShadowRollupRule(Protocol):
    """A rule a shadow rollup must pass. Check returns its problems, or none."""

    def check(self, item: ShadowRollup) -> list[str]: ...


@dataclass
class ShadowRollupAmountRangeRule:
    min: float
    max: float

    def check(self, item: ShadowRollup) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowRollupSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ShadowRollup) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowRollupSegmentLengthRule:
    max_length: int

    def check(self, item: ShadowRollup) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowRollupRequiredCodeRule:
    message: str

    def check(self, item: ShadowRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowRollupChecksumLengthRule:
    max_length: int

    def check(self, item: ShadowRollup) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowRollupValidator:
    """Runs every rule of a shadow rollup."""

    rules: list[ShadowRollupRule]

    def validate(self, item: ShadowRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_rollup_validator() -> ShadowRollupValidator:
    return ShadowRollupValidator(
        rules=[ShadowRollupAmountRangeRule(min=9.6, max=4124.1), ShadowRollupSampleRateRangeRule(min=1.5, max=1715.1), ShadowRollupSegmentLengthRule(max_length=32), ShadowRollupRequiredCodeRule(message="shadow rollup needs this field"), ShadowRollupChecksumLengthRule(max_length=80)],
    )


class ShadowRollupStore(Protocol):
    """Keeps shadow rollups by code."""

    def find(self, code: str) -> ShadowRollup | None: ...

    def save(self, item: ShadowRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowRollup]: ...


@dataclass
class MemoryShadowRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowRollup]
    order: list[str]

    def find(self, code: str) -> ShadowRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowRollup) -> None:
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

    def list(self) -> list[ShadowRollup]:
        out: list[ShadowRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_rollup_store() -> ShadowRollupStore:
    return MemoryShadowRollupStore(items={}, order=[])


@dataclass
class CachedShadowRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowRollupStore
    entries: dict[str, ShadowRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowRollup]:
        return self.inner.list()


def new_cached_shadow_rollup_store(inner: MemoryShadowRollupStore, ttl: int, clock: Clock) -> ShadowRollupStore:
    return CachedShadowRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowRollupQuery:
    """Selects shadow rollups. Empty fields match all."""

    segment: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowRollup]) -> list[ShadowRollup]:
        matched: list[ShadowRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_rollups(store: ShadowRollupStore, query: ShadowRollupQuery) -> list[ShadowRollup]:
    return query.apply(store.list())


class ShadowRollupStep(Protocol):
    """One step of the shadow rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowRollup, value: float) -> float: ...


@dataclass
class ShadowRollupSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ShadowRollup, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumShadowRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredShadowRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ShadowRollupEngine:
    """Runs the shadow rollup steps in order and keeps a trace of each."""

    steps: list[ShadowRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowRollup) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_rollup_engine() -> ShadowRollupEngine:
    return ShadowRollupEngine(
        steps=[ShadowRollupSampleRateOffsetAdjuster(weight=1.95), MinimumShadowRollupAdjuster(minimum=16.7), TieredShadowRollupAdjuster(bounds=[282.0, 7570.0], rates=[1.13, 1.09])],
        trace=[],
        floor=0.3,
        ceiling=73751.7,
    )


@dataclass
class ShadowRollupView:
    """How screens and exports show a shadow rollup."""

    code: str
    title: str
    segment_text: str
    checksum: str
    cost: str
    external_ref: str
    amount_text: str
    sample_rate: str
    window_days: str
    weight: str
    status_label: str


def to_shadow_rollup_view(item: ShadowRollup) -> ShadowRollupView:
    return ShadowRollupView(
        code=item.code,
        title=truncate(item.title, 64),
        segment_text=item.segment,
        checksum=item.checksum,
        cost=format(item.cost, ".2f"),
        external_ref=item.external_ref,
        amount_text=format(item.amount, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        window_days=str(item.window_days),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_rollup_views(items: list[ShadowRollup]) -> list[ShadowRollupView]:
    views: list[ShadowRollupView] = []
    for item in items:
        views.append(to_shadow_rollup_view(item))
    return views


def sum_shadow_rollup_view(view: ShadowRollupView) -> float:
    parsed_cost = float(view.cost)
    parsed_amount = float(view.amount_text)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_cost + parsed_amount + parsed_sample_rate


@dataclass
class ShadowRollupDesk:
    """Moves shadow rollups through their life cycle and keeps a journal of what it did."""

    store: ShadowRollupStore
    validator: ShadowRollupValidator
    clock: Clock
    journal: list[str]
    engine: ShadowRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowRollupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowRollupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow rollup {code} not found")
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


def new_shadow_rollup_desk(store: ShadowRollupStore, clock: Clock) -> ShadowRollupDesk:
    return ShadowRollupDesk(
        store=store,
        validator=default_shadow_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_rollup_engine(),
    )


def classify_shadow_rollup(score: float) -> str:
    """Names the band a shadow rollup score falls in."""
    if score < 6.0:
        return "low"
    if score < 14.2:
        return "minimal"
    if score < 32.1:
        return "medium"
    return "critical"


def shadow_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def shadow_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
