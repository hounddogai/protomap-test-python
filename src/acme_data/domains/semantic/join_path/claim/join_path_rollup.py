"""Join path rollups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class JoinPathRollupStatus(StrEnum):
    """Where a join path rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class JoinPathRollup:
    """A join path rollup. Its code is unique within a tenant."""

    code: str
    label: str
    weight: float
    phone: str
    column: str
    model_id: str
    description: str
    watermark: int
    ceiling: float
    grace_days: int
    sequence: int
    status: JoinPathRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: JoinPathRollupStatus) -> bool:
        match self.status:
            case JoinPathRollupStatus.DRAFT:
                return next_ == JoinPathRollupStatus.PENDING
            case JoinPathRollupStatus.PENDING:
                match next_:
                    case JoinPathRollupStatus.SUSPENDED | JoinPathRollupStatus.CLOSED:
                        return True
                return False
            case JoinPathRollupStatus.ACTIVE:
                return next_ == JoinPathRollupStatus.SUSPENDED
            case JoinPathRollupStatus.SUSPENDED:
                match next_:
                    case JoinPathRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'join path rollup'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.grace_days) + float(self.sequence), 2)

    def copy(self) -> JoinPathRollup:
        return JoinPathRollup(
            code=self.code,
            label=self.label,
            weight=self.weight,
            phone=self.phone,
            column=self.column,
            model_id=self.model_id,
            description=self.description,
            watermark=self.watermark,
            ceiling=self.ceiling,
            grace_days=self.grace_days,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_join_path_rollup(code: str, label: str) -> JoinPathRollup:
    """Starts a join path rollup in status draft."""
    return JoinPathRollup(
        code=code,
        label=label,
        weight=0.0,
        phone="",
        column="",
        model_id="",
        description="",
        watermark=0,
        ceiling=0.0,
        grace_days=0,
        sequence=0,
        status=JoinPathRollupStatus.DRAFT,
    )


class JoinPathRollupRule(Protocol):
    """A rule a join path rollup must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathRollup) -> list[str]: ...


@dataclass
class JoinPathRollupCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathRollupWeightRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathRollup) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathRollupRequiredColumnRule:
    message: str

    def check(self, item: JoinPathRollup) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathRollupWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathRollup) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class JoinPathRollupLabelLengthRule:
    max_length: int

    def check(self, item: JoinPathRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathRollupRequiredCodeRule:
    message: str

    def check(self, item: JoinPathRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathRollupValidator:
    """Runs every rule of a join path rollup."""

    rules: list[JoinPathRollupRule]

    def validate(self, item: JoinPathRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_rollup_validator() -> JoinPathRollupValidator:
    return JoinPathRollupValidator(
        rules=[JoinPathRollupCodePrefixRule(prefix="X"), JoinPathRollupWeightRangeRule(min=1.0, max=5003.7), JoinPathRollupRequiredColumnRule(message="join path rollup needs a value"), JoinPathRollupWatermarkRangeRule(min=32, max=255), JoinPathRollupLabelLengthRule(max_length=86400), JoinPathRollupRequiredCodeRule(message="join path rollup needs an entry")],
    )


class JoinPathRollupStore(Protocol):
    """Keeps join path rollups by code."""

    def find(self, code: str) -> JoinPathRollup | None: ...

    def save(self, item: JoinPathRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathRollup]: ...


@dataclass
class MemoryJoinPathRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathRollup]
    order: list[str]

    def find(self, code: str) -> JoinPathRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathRollup) -> None:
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

    def list(self) -> list[JoinPathRollup]:
        out: list[JoinPathRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_rollup_store() -> JoinPathRollupStore:
    return MemoryJoinPathRollupStore(items={}, order=[])


@dataclass
class CachedJoinPathRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathRollupStore
    entries: dict[str, JoinPathRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathRollup]:
        return self.inner.list()


def new_cached_join_path_rollup_store(
    inner: MemoryJoinPathRollupStore,
    ttl: int,
    clock: Clock,
) -> JoinPathRollupStore:
    return CachedJoinPathRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathRollupQuery:
    """Selects join path rollups. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathRollup]) -> list[JoinPathRollup]:
        matched: list[JoinPathRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_rollups(store: JoinPathRollupStore, query: JoinPathRollupQuery) -> list[JoinPathRollup]:
    return query.apply(store.list())


class JoinPathRollupModifier(Protocol):
    """One step of the join path rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathRollup, value: float) -> float: ...


@dataclass
class JoinPathRollupWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: JoinPathRollup, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredJoinPathRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentJoinPathRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathRollupEngine:
    """Runs the join path rollup steps in order and keeps a trace of each."""

    steps: list[JoinPathRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathRollup) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[JoinPathRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_rollup_engine() -> JoinPathRollupEngine:
    return JoinPathRollupEngine(
        steps=[JoinPathRollupWeightOffsetAdjuster(weight=0.43), TieredJoinPathRollupAdjuster(bounds=[1178.0, 1830.0, 5764.0], rates=[1.09, 0.97, 0.93]), PercentJoinPathRollupAdjuster(percent=-6.1)],
        trace=[],
        floor=2.4,
        ceiling=60508.6,
    )


@dataclass
class JoinPathRollupManager:
    """Moves join path rollups through their life cycle and keeps a journal of what it did."""

    store: JoinPathRollupStore
    validator: JoinPathRollupValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path rollup {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_join_path_rollup_manager(store: JoinPathRollupStore, clock: Clock) -> JoinPathRollupManager:
    return JoinPathRollupManager(
        store=store,
        validator=default_join_path_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_rollup_engine(),
    )


def join_path_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_join_path_rollup(score: float) -> str:
    """Names the band a join path rollup score falls in."""
    if score < 15.0:
        return "low"
    if score < 63.9:
        return "ok"
    return "watch"


def join_path_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
