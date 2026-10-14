"""Consumer lag slots: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagSlotStatus(StrEnum):
    """Where a consumer lag slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsumerLagSlot:
    """A consumer lag slot. Its code is unique within a tenant."""

    code: str
    title: str
    visible: bool
    checksum: str
    column: str
    owner_id: str
    attributes: dict[str, str]
    weight: float
    limit: int
    status: ConsumerLagSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagSlotStatus) -> bool:
        match self.status:
            case ConsumerLagSlotStatus.PLANNED:
                return next_ == ConsumerLagSlotStatus.COMPLETED
            case ConsumerLagSlotStatus.SCHEDULED:
                match next_:
                    case ConsumerLagSlotStatus.CANCELLED:
                        return True
                return False
            case ConsumerLagSlotStatus.IN_PROGRESS:
                match next_:
                    case ConsumerLagSlotStatus.COMPLETED:
                        return True
                return False
            case ConsumerLagSlotStatus.COMPLETED:
                return next_ == ConsumerLagSlotStatus.CANCELLED
        return False

    def move_to(self, next_: ConsumerLagSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.weight - float(self.limit), 2)

    def copy(self) -> ConsumerLagSlot:
        return ConsumerLagSlot(
            code=self.code,
            title=self.title,
            visible=self.visible,
            checksum=self.checksum,
            column=self.column,
            owner_id=self.owner_id,
            attributes=self.attributes,
            weight=self.weight,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_slot(code: str, title: str) -> ConsumerLagSlot:
    """Starts a consumer lag slot in status planned."""
    return ConsumerLagSlot(
        code=code,
        title=title,
        visible=False,
        checksum="",
        column="",
        owner_id="",
        attributes={},
        weight=0.0,
        limit=0,
        status=ConsumerLagSlotStatus.PLANNED,
    )


class ConsumerLagSlotRule(Protocol):
    """A rule a consumer lag slot must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagSlot) -> list[str]: ...


@dataclass
class ConsumerLagSlotCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagSlotTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagSlotChecksumLengthRule:
    max_length: int

    def check(self, item: ConsumerLagSlot) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagSlotRequiredColumnRule:
    message: str

    def check(self, item: ConsumerLagSlot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagSlotRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class ConsumerLagSlotValidator:
    """Runs every rule of a consumer lag slot."""

    rules: list[ConsumerLagSlotRule]

    def validate(self, item: ConsumerLagSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_slot_validator() -> ConsumerLagSlotValidator:
    return ConsumerLagSlotValidator(
        rules=[ConsumerLagSlotCodeLengthRule(max_length=255), ConsumerLagSlotTitleLengthRule(max_length=16), ConsumerLagSlotChecksumLengthRule(max_length=16), ConsumerLagSlotRequiredColumnRule(message="consumer lag slot needs this field"), ConsumerLagSlotRequiredTitleRule(message="consumer lag slot needs a value"), ConsumerLagSlotAllowedCodeRule(allowed=["seasonal", "legacy", "rolling"])],
    )


class ConsumerLagSlotStore(Protocol):
    """Keeps consumer lag slots by code."""

    def find(self, code: str) -> ConsumerLagSlot | None: ...

    def save(self, item: ConsumerLagSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagSlot]: ...


@dataclass
class MemoryConsumerLagSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagSlot]
    order: list[str]

    def find(self, code: str) -> ConsumerLagSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagSlot) -> None:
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

    def list(self) -> list[ConsumerLagSlot]:
        out: list[ConsumerLagSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_slot_store() -> ConsumerLagSlotStore:
    return MemoryConsumerLagSlotStore(items={}, order=[])


@dataclass
class CachedConsumerLagSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagSlotStore
    entries: dict[str, ConsumerLagSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagSlot]:
        return self.inner.list()


def new_cached_consumer_lag_slot_store(
    inner: MemoryConsumerLagSlotStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagSlotStore:
    return CachedConsumerLagSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagSlotQuery:
    """Selects consumer lag slots. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagSlot]) -> list[ConsumerLagSlot]:
        matched: list[ConsumerLagSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_slots(store: ConsumerLagSlotStore, query: ConsumerLagSlotQuery) -> list[ConsumerLagSlot]:
    return query.apply(store.list())


class ConsumerLagSlotAdjuster(Protocol):
    """One step of the consumer lag slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagSlot, value: float) -> float: ...


@dataclass
class CapConsumerLagSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredConsumerLagSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsumerLagSlotWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ConsumerLagSlot, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class ConsumerLagSlotEngine:
    """Runs the consumer lag slot steps in order and keeps a trace of each."""

    steps: list[ConsumerLagSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagSlot) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_slot_engine() -> ConsumerLagSlotEngine:
    return ConsumerLagSlotEngine(
        steps=[CapConsumerLagSlotAdjuster(cap=4160.0), TieredConsumerLagSlotAdjuster(bounds=[4565.0, 6438.0], rates=[0.96, 1.05]), ConsumerLagSlotWeightOffsetAdjuster(weight=1.04)],
        trace=[],
        floor=2.4,
        ceiling=98600.5,
    )


@dataclass
class ConsumerLagSlotView:
    """How screens and exports show a consumer lag slot."""

    code_text: str
    title_text: str
    visible: str
    checksum: str
    column: str
    owner_id: str
    weight_text: str
    limit: str
    status_label: str


def to_consumer_lag_slot_view(item: ConsumerLagSlot) -> ConsumerLagSlotView:
    return ConsumerLagSlotView(
        code_text=truncate(item.code, 40),
        title_text=item.title,
        visible=f"{item.visible}",
        checksum=item.checksum,
        column=truncate(item.column, 40),
        owner_id=item.owner_id,
        weight_text=format(item.weight, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_slot_views(items: list[ConsumerLagSlot]) -> list[ConsumerLagSlotView]:
    views: list[ConsumerLagSlotView] = []
    for item in items:
        views.append(to_consumer_lag_slot_view(item))
    return views


def sum_consumer_lag_slot_view(view: ConsumerLagSlotView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_limit = int(view.limit)
    return parsed_weight + float(parsed_limit)


@dataclass
class ConsumerLagSlotReport:
    """Totals of consumer lag slots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_consumer_lag_slot_report(title: str, items: list[ConsumerLagSlot], clock: Clock) -> ConsumerLagSlotReport:
    groups: dict[str, list[ConsumerLagSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ConsumerLagSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsumerLagSlotService:
    """Moves consumer lag slots through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagSlotStore
    validator: ConsumerLagSlotValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagSlotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagSlotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag slot {code} not found")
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


def new_consumer_lag_slot_service(store: ConsumerLagSlotStore, clock: Clock) -> ConsumerLagSlotService:
    return ConsumerLagSlotService(
        store=store,
        validator=default_consumer_lag_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_slot_engine(),
    )


def normalize_consumer_lag_slot_code(code: str) -> str:
    """Puts a consumer lag slot code in its canonical CLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLS-"):
        return clean
    return f"CLS-{clean.replace(' ', '-')}"


def consumer_lag_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_consumer_lag_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
