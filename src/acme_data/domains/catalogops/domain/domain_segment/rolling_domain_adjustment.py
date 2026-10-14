"""Rolling domain adjustments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class RollingDomainAdjustmentStatus(StrEnum):
    """Where a rolling domain adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingDomainAdjustment:
    """One rolling domain adjustment, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    description: str
    threshold: float
    category: str
    watermark: int
    partition: str
    window_days: int
    bytes_scanned: int
    cost: float
    status: RollingDomainAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDomainAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingDomainAdjustmentStatus) -> bool:
        match self.status:
            case RollingDomainAdjustmentStatus.CREATED:
                match next_:
                    case RollingDomainAdjustmentStatus.PUBLISHED | RollingDomainAdjustmentStatus.RETIRED:
                        return True
                return False
            case RollingDomainAdjustmentStatus.VALIDATED:
                match next_:
                    case RollingDomainAdjustmentStatus.PUBLISHED | RollingDomainAdjustmentStatus.RETIRED:
                        return True
                return False
            case RollingDomainAdjustmentStatus.PUBLISHED:
                match next_:
                    case RollingDomainAdjustmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingDomainAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling domain adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling domain adjustment'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.window_days) - float(self.watermark), 2)

    def copy(self) -> RollingDomainAdjustment:
        return RollingDomainAdjustment(
            code=self.code,
            title=self.title,
            channel=self.channel,
            description=self.description,
            threshold=self.threshold,
            category=self.category,
            watermark=self.watermark,
            partition=self.partition,
            window_days=self.window_days,
            bytes_scanned=self.bytes_scanned,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_domain_adjustment(code: str, title: str) -> RollingDomainAdjustment:
    """Starts a rolling domain adjustment in status created."""
    return RollingDomainAdjustment(
        code=code,
        title=title,
        channel="",
        description="",
        threshold=0.0,
        category="",
        watermark=0,
        partition="",
        window_days=0,
        bytes_scanned=0,
        cost=0.0,
        status=RollingDomainAdjustmentStatus.CREATED,
    )


class RollingDomainAdjustmentRule(Protocol):
    """A rule a rolling domain adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RollingDomainAdjustment) -> list[str]: ...


@dataclass
class RollingDomainAdjustmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RollingDomainAdjustment) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDomainAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: RollingDomainAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDomainAdjustmentDescriptionLengthRule:
    max_length: int

    def check(self, item: RollingDomainAdjustment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDomainAdjustmentRequiredChannelRule:
    message: str

    def check(self, item: RollingDomainAdjustment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDomainAdjustmentValidator:
    """Runs every rule of a rolling domain adjustment."""

    rules: list[RollingDomainAdjustmentRule]

    def validate(self, item: RollingDomainAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingDomainAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDomainAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_domain_adjustment_validator() -> RollingDomainAdjustmentValidator:
    return RollingDomainAdjustmentValidator(
        rules=[RollingDomainAdjustmentBytesScannedRangeRule(min=120, max=255), RollingDomainAdjustmentRequiredTitleRule(message="rolling domain adjustment needs this field"), RollingDomainAdjustmentDescriptionLengthRule(max_length=1000), RollingDomainAdjustmentRequiredChannelRule(message="rolling domain adjustment needs a value")],
    )


class RollingDomainAdjustmentStore(Protocol):
    """Keeps rolling domain adjustments by code."""

    def find(self, code: str) -> RollingDomainAdjustment | None: ...

    def save(self, item: RollingDomainAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDomainAdjustment]: ...


@dataclass
class MemoryRollingDomainAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDomainAdjustment]
    order: list[str]

    def find(self, code: str) -> RollingDomainAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDomainAdjustment) -> None:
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

    def list(self) -> list[RollingDomainAdjustment]:
        out: list[RollingDomainAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_domain_adjustment_store() -> RollingDomainAdjustmentStore:
    return MemoryRollingDomainAdjustmentStore(items={}, order=[])


@dataclass
class CachedRollingDomainAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDomainAdjustmentStore
    entries: dict[str, RollingDomainAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDomainAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDomainAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDomainAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDomainAdjustment]:
        return self.inner.list()


def new_cached_rolling_domain_adjustment_store(
    inner: MemoryRollingDomainAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RollingDomainAdjustmentStore:
    return CachedRollingDomainAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDomainAdjustmentQuery:
    """Selects rolling domain adjustments. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDomainAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDomainAdjustment]) -> list[RollingDomainAdjustment]:
        matched: list[RollingDomainAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_domain_adjustments(
    store: RollingDomainAdjustmentStore,
    query: RollingDomainAdjustmentQuery,
) -> list[RollingDomainAdjustment]:
    return query.apply(store.list())


class RollingDomainAdjustmentAdjuster(Protocol):
    """One step of the rolling domain adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDomainAdjustment, value: float) -> float: ...


@dataclass
class MinimumRollingDomainAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDomainAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollingDomainAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDomainAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRollingDomainAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDomainAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingDomainAdjustmentEngine:
    """Runs the rolling domain adjustment steps in order and keeps a trace of each."""

    steps: list[RollingDomainAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDomainAdjustment) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingDomainAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_domain_adjustment_engine(flags: Registry) -> RollingDomainAdjustmentEngine:
    return RollingDomainAdjustmentEngine(
        steps=[MinimumRollingDomainAdjustmentAdjuster(minimum=13.2), RoundingRollingDomainAdjustmentAdjuster(step=0.1), FlaggedRollingDomainAdjustmentAdjuster(flags=flags, flag="rolling-domain-adjustment-fallback", percent=1.1)],
        trace=[],
        floor=4.9,
        ceiling=27248.4,
    )


@dataclass
class RollingDomainAdjustmentService:
    """Moves rolling domain adjustments through their life cycle and keeps a journal of what it did."""

    store: RollingDomainAdjustmentStore
    validator: RollingDomainAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: RollingDomainAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling domain adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingDomainAdjustmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling domain adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingDomainAdjustmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling domain adjustment {code} not found")
        result = self.engine.price(item)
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


def new_rolling_domain_adjustment_service(
    store: RollingDomainAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> RollingDomainAdjustmentService:
    return RollingDomainAdjustmentService(
        store=store,
        validator=default_rolling_domain_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_domain_adjustment_engine(flags),
    )


def normalize_rolling_domain_adjustment_code(code: str) -> str:
    """Puts a rolling domain adjustment code in its canonical RDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDA-"):
        return clean
    return f"RDA-{clean.replace(' ', '-')}"


def rolling_domain_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21827.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21827.0:
            break
        spent += amount
        accepted += 1
    return accepted
