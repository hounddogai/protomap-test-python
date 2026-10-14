"""Rolling dead letter tiers: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollingDeadLetterTierStatus(StrEnum):
    """Where a rolling dead letter tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingDeadLetterTier:
    """A rolling dead letter tier as the dead letter team keeps it."""

    code: str
    name: str
    checksum: str
    country: str
    watermark: int
    weight: float
    schema_version: int
    phone: str
    dataset_id: str
    status: RollingDeadLetterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeadLetterTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingDeadLetterTierStatus) -> bool:
        match self.status:
            case RollingDeadLetterTierStatus.IDLE:
                return next_ == RollingDeadLetterTierStatus.DRAINING or next_ == RollingDeadLetterTierStatus.STOPPED
            case RollingDeadLetterTierStatus.WARMING:
                match next_:
                    case RollingDeadLetterTierStatus.READY:
                        return True
                return False
            case RollingDeadLetterTierStatus.READY:
                match next_:
                    case RollingDeadLetterTierStatus.STOPPED:
                        return True
                return False
            case RollingDeadLetterTierStatus.DRAINING:
                return next_ == RollingDeadLetterTierStatus.STOPPED
        return False

    def move_to(self, next_: RollingDeadLetterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling dead letter tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(self.weight * float(self.schema_version), 2)

    def copy(self) -> RollingDeadLetterTier:
        return RollingDeadLetterTier(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            country=self.country,
            watermark=self.watermark,
            weight=self.weight,
            schema_version=self.schema_version,
            phone=self.phone,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_dead_letter_tier(code: str, name: str) -> RollingDeadLetterTier:
    """Starts a rolling dead letter tier in status idle."""
    return RollingDeadLetterTier(
        code=code,
        name=name,
        checksum="",
        country="",
        watermark=0,
        weight=0.0,
        schema_version=0,
        phone="",
        dataset_id="",
        status=RollingDeadLetterTierStatus.IDLE,
    )


class RollingDeadLetterTierRule(Protocol):
    """A rule a rolling dead letter tier must pass. Check returns its problems, or none."""

    def check(self, item: RollingDeadLetterTier) -> list[str]: ...


@dataclass
class RollingDeadLetterTierAllowedCountryRule:
    allowed: list[str]

    def check(self, item: RollingDeadLetterTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is unknown"]
        return []


@dataclass
class RollingDeadLetterTierWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollingDeadLetterTier) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDeadLetterTierCodeLengthRule:
    max_length: int

    def check(self, item: RollingDeadLetterTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeadLetterTierNameLengthRule:
    max_length: int

    def check(self, item: RollingDeadLetterTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeadLetterTierValidator:
    """Runs every rule of a rolling dead letter tier."""

    rules: list[RollingDeadLetterTierRule]

    def validate(self, item: RollingDeadLetterTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingDeadLetterTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDeadLetterTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_dead_letter_tier_validator() -> RollingDeadLetterTierValidator:
    return RollingDeadLetterTierValidator(
        rules=[RollingDeadLetterTierAllowedCountryRule(allowed=["batched", "tiered", "scheduled"]), RollingDeadLetterTierWatermarkRangeRule(min=16, max=86400), RollingDeadLetterTierCodeLengthRule(max_length=120), RollingDeadLetterTierNameLengthRule(max_length=16)],
    )


class RollingDeadLetterTierStore(Protocol):
    """Keeps rolling dead letter tiers by code."""

    def find(self, code: str) -> RollingDeadLetterTier | None: ...

    def save(self, item: RollingDeadLetterTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDeadLetterTier]: ...


@dataclass
class MemoryRollingDeadLetterTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDeadLetterTier]
    order: list[str]

    def find(self, code: str) -> RollingDeadLetterTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDeadLetterTier) -> None:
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

    def list(self) -> list[RollingDeadLetterTier]:
        out: list[RollingDeadLetterTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_dead_letter_tier_store() -> RollingDeadLetterTierStore:
    return MemoryRollingDeadLetterTierStore(items={}, order=[])


@dataclass
class CachedRollingDeadLetterTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDeadLetterTierStore
    entries: dict[str, RollingDeadLetterTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDeadLetterTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDeadLetterTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDeadLetterTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDeadLetterTier]:
        return self.inner.list()


def new_cached_rolling_dead_letter_tier_store(
    inner: MemoryRollingDeadLetterTierStore,
    ttl: int,
    clock: Clock,
) -> RollingDeadLetterTierStore:
    return CachedRollingDeadLetterTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDeadLetterTierQuery:
    """Selects rolling dead letter tiers. Empty fields match all."""

    country: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDeadLetterTier) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDeadLetterTier]) -> list[RollingDeadLetterTier]:
        matched: list[RollingDeadLetterTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_dead_letter_tiers(
    store: RollingDeadLetterTierStore,
    query: RollingDeadLetterTierQuery,
) -> list[RollingDeadLetterTier]:
    return query.apply(store.list())


class RollingDeadLetterTierAdjuster(Protocol):
    """One step of the rolling dead letter tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDeadLetterTier, value: float) -> float: ...


@dataclass
class CapRollingDeadLetterTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingDeadLetterTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingDeadLetterTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDeadLetterTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingDeadLetterTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDeadLetterTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingDeadLetterTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDeadLetterTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryRollingDeadLetterTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RollingDeadLetterTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingDeadLetterTierSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: RollingDeadLetterTier, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class RollingDeadLetterTierEngine:
    """Runs the rolling dead letter tier steps in order and keeps a trace of each."""

    steps: list[RollingDeadLetterTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingDeadLetterTier) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[RollingDeadLetterTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_dead_letter_tier_engine(flags: Registry) -> RollingDeadLetterTierEngine:
    return RollingDeadLetterTierEngine(
        steps=[CapRollingDeadLetterTierAdjuster(cap=7066.0), RoundingRollingDeadLetterTierAdjuster(step=0.1), PercentRollingDeadLetterTierAdjuster(percent=-10.2), FlaggedRollingDeadLetterTierAdjuster(flags=flags, flag="rolling-dead-letter-tier-scheduled", percent=0.1), CountryRollingDeadLetterTierAdjuster(factors={"east": 1.14}), RollingDeadLetterTierSchemaVersionOffsetAdjuster(weight=0.83)],
        trace=[],
        floor=3.0,
        ceiling=21107.9,
    )


@dataclass
class RollingDeadLetterTierView:
    """How screens and exports show a rolling dead letter tier."""

    code: str
    name: str
    checksum: str
    country: str
    watermark: str
    weight: str
    schema_version: str
    phone_text: str
    dataset_id: str
    status_label: str


def to_rolling_dead_letter_tier_view(item: RollingDeadLetterTier) -> RollingDeadLetterTierView:
    return RollingDeadLetterTierView(
        code=item.code,
        name=item.name,
        checksum=truncate(item.checksum, 120),
        country=truncate(item.country, 80),
        watermark=str(item.watermark),
        weight=format(item.weight, ".2f"),
        schema_version=str(item.schema_version),
        phone_text=item.phone,
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_dead_letter_tier_views(items: list[RollingDeadLetterTier]) -> list[RollingDeadLetterTierView]:
    views: list[RollingDeadLetterTierView] = []
    for item in items:
        views.append(to_rolling_dead_letter_tier_view(item))
    return views


def sum_rolling_dead_letter_tier_view(view: RollingDeadLetterTierView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_weight = float(view.weight)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_watermark) + parsed_weight + float(parsed_schema_version)


@dataclass
class RollingDeadLetterTierManager:
    """Moves rolling dead letter tiers through their life cycle and keeps a journal of what it did."""

    store: RollingDeadLetterTierStore
    validator: RollingDeadLetterTierValidator
    clock: Clock
    journal: list[str]
    engine: RollingDeadLetterTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dead letter tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingDeadLetterTierStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dead letter tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingDeadLetterTierStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dead letter tier {code} not found")
        result = self.engine.run(item)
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


def new_rolling_dead_letter_tier_manager(
    store: RollingDeadLetterTierStore,
    clock: Clock,
    flags: Registry,
) -> RollingDeadLetterTierManager:
    return RollingDeadLetterTierManager(
        store=store,
        validator=default_rolling_dead_letter_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_dead_letter_tier_engine(flags),
    )


def rolling_dead_letter_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def rolling_dead_letter_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
