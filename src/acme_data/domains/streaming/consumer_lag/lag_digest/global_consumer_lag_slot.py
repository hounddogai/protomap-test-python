"""Global consumer lag slots: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalConsumerLagSlotStatus(StrEnum):
    """Where a global consumer lag slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalConsumerLagSlot:
    """A global consumer lag slot as the consumer lag team keeps it."""

    code: str
    name: str
    version: int
    amount: float
    channel: str
    status: GlobalConsumerLagSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalConsumerLagSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalConsumerLagSlotStatus) -> bool:
        match self.status:
            case GlobalConsumerLagSlotStatus.REQUESTED:
                return next_ == GlobalConsumerLagSlotStatus.GRANTED
            case GlobalConsumerLagSlotStatus.GRANTED:
                match next_:
                    case GlobalConsumerLagSlotStatus.EXPIRED:
                        return True
                return False
            case GlobalConsumerLagSlotStatus.REVOKED:
                return next_ == GlobalConsumerLagSlotStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalConsumerLagSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global consumer lag slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(self.amount + float(self.version), 2)

    def copy(self) -> GlobalConsumerLagSlot:
        return GlobalConsumerLagSlot(
            code=self.code,
            name=self.name,
            version=self.version,
            amount=self.amount,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_consumer_lag_slot(code: str, name: str) -> GlobalConsumerLagSlot:
    """Starts a global consumer lag slot in status requested."""
    return GlobalConsumerLagSlot(
        code=code,
        name=name,
        version=0,
        amount=0.0,
        channel="",
        status=GlobalConsumerLagSlotStatus.REQUESTED,
    )


class GlobalConsumerLagSlotRule(Protocol):
    """A rule a global consumer lag slot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalConsumerLagSlot) -> list[str]: ...


@dataclass
class GlobalConsumerLagSlotVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalConsumerLagSlot) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class GlobalConsumerLagSlotCodePrefixRule:
    prefix: str

    def check(self, item: GlobalConsumerLagSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalConsumerLagSlotRequiredChannelRule:
    message: str

    def check(self, item: GlobalConsumerLagSlot) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConsumerLagSlotRequiredCodeRule:
    message: str

    def check(self, item: GlobalConsumerLagSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConsumerLagSlotNameLengthRule:
    max_length: int

    def check(self, item: GlobalConsumerLagSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalConsumerLagSlotChannelLengthRule:
    max_length: int

    def check(self, item: GlobalConsumerLagSlot) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalConsumerLagSlotValidator:
    """Runs every rule of a global consumer lag slot."""

    rules: list[GlobalConsumerLagSlotRule]

    def validate(self, item: GlobalConsumerLagSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalConsumerLagSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalConsumerLagSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_consumer_lag_slot_validator() -> GlobalConsumerLagSlotValidator:
    return GlobalConsumerLagSlotValidator(
        rules=[GlobalConsumerLagSlotVersionRangeRule(min=16, max=1000), GlobalConsumerLagSlotCodePrefixRule(prefix="OPS"), GlobalConsumerLagSlotRequiredChannelRule(message="global consumer lag slot needs this field"), GlobalConsumerLagSlotRequiredCodeRule(message="global consumer lag slot needs an entry"), GlobalConsumerLagSlotNameLengthRule(max_length=120), GlobalConsumerLagSlotChannelLengthRule(max_length=1000)],
    )


class GlobalConsumerLagSlotStore(Protocol):
    """Keeps global consumer lag slots by code."""

    def find(self, code: str) -> GlobalConsumerLagSlot | None: ...

    def save(self, item: GlobalConsumerLagSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalConsumerLagSlot]: ...


@dataclass
class MemoryGlobalConsumerLagSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalConsumerLagSlot]
    order: list[str]

    def find(self, code: str) -> GlobalConsumerLagSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalConsumerLagSlot) -> None:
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

    def list(self) -> list[GlobalConsumerLagSlot]:
        out: list[GlobalConsumerLagSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_consumer_lag_slot_store() -> GlobalConsumerLagSlotStore:
    return MemoryGlobalConsumerLagSlotStore(items={}, order=[])


@dataclass
class CachedGlobalConsumerLagSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalConsumerLagSlotStore
    entries: dict[str, GlobalConsumerLagSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalConsumerLagSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalConsumerLagSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalConsumerLagSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalConsumerLagSlot]:
        return self.inner.list()


def new_cached_global_consumer_lag_slot_store(
    inner: MemoryGlobalConsumerLagSlotStore,
    ttl: int,
    clock: Clock,
) -> GlobalConsumerLagSlotStore:
    return CachedGlobalConsumerLagSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalConsumerLagSlotQuery:
    """Selects global consumer lag slots. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalConsumerLagSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalConsumerLagSlot]) -> list[GlobalConsumerLagSlot]:
        matched: list[GlobalConsumerLagSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_consumer_lag_slots(
    store: GlobalConsumerLagSlotStore,
    query: GlobalConsumerLagSlotQuery,
) -> list[GlobalConsumerLagSlot]:
    return query.apply(store.list())


class GlobalConsumerLagSlotModifier(Protocol):
    """One step of the global consumer lag slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalConsumerLagSlot, value: float) -> float: ...


@dataclass
class CapGlobalConsumerLagSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalConsumerLagSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalConsumerLagSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalConsumerLagSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelGlobalConsumerLagSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlobalConsumerLagSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalConsumerLagSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalConsumerLagSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalConsumerLagSlotVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: GlobalConsumerLagSlot, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class GlobalConsumerLagSlotEngine:
    """Runs the global consumer lag slot steps in order and keeps a trace of each."""

    steps: list[GlobalConsumerLagSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalConsumerLagSlot) -> float:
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

    def evaluate_all(self, items: list[GlobalConsumerLagSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_consumer_lag_slot_engine(flags: Registry) -> GlobalConsumerLagSlotEngine:
    return GlobalConsumerLagSlotEngine(
        steps=[CapGlobalConsumerLagSlotAdjuster(cap=22749.0), FlaggedGlobalConsumerLagSlotAdjuster(flags=flags, flag="global-consumer-lag-slot-pending", percent=1.1), ChannelGlobalConsumerLagSlotAdjuster(factors={"east": 1.24, "central": 1.27}), PercentGlobalConsumerLagSlotAdjuster(percent=9.6), GlobalConsumerLagSlotVersionOffsetAdjuster(weight=0.41)],
        trace=[],
        floor=0.2,
        ceiling=14283.5,
    )


@dataclass
class GlobalConsumerLagSlotReport:
    """Totals of global consumer lag slots by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_global_consumer_lag_slot_report(
    title: str,
    items: list[GlobalConsumerLagSlot],
    clock: Clock,
) -> GlobalConsumerLagSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return GlobalConsumerLagSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalConsumerLagSlotManager:
    """Moves global consumer lag slots through their life cycle and keeps a journal of what it did."""

    store: GlobalConsumerLagSlotStore
    validator: GlobalConsumerLagSlotValidator
    clock: Clock
    journal: list[str]
    engine: GlobalConsumerLagSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global consumer lag slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalConsumerLagSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global consumer lag slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalConsumerLagSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global consumer lag slot {code} not found")
        result = self.engine.compute(item)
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


def new_global_consumer_lag_slot_manager(
    store: GlobalConsumerLagSlotStore,
    clock: Clock,
    flags: Registry,
) -> GlobalConsumerLagSlotManager:
    return GlobalConsumerLagSlotManager(
        store=store,
        validator=default_global_consumer_lag_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_global_consumer_lag_slot_engine(flags),
    )


def merge_global_consumer_lag_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_consumer_lag_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
