"""Scheduled sync run slots: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSyncRunSlotStatus(StrEnum):
    """Where a scheduled sync run slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledSyncRunSlot:
    """A scheduled sync run slot as the sync run team keeps it."""

    code: str
    label: str
    pinned: bool
    window_days: int
    grace_days: int
    amount: float
    watermark: int
    revision: int
    status: ScheduledSyncRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSyncRunSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledSyncRunSlotStatus) -> bool:
        match self.status:
            case ScheduledSyncRunSlotStatus.PROPOSED:
                return next_ == ScheduledSyncRunSlotStatus.APPROVED or next_ == ScheduledSyncRunSlotStatus.REJECTED
            case ScheduledSyncRunSlotStatus.APPROVED:
                return next_ == ScheduledSyncRunSlotStatus.REJECTED
            case ScheduledSyncRunSlotStatus.REJECTED:
                match next_:
                    case ScheduledSyncRunSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledSyncRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled sync run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'scheduled sync run slot'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) - float(self.grace_days), 2)

    def copy(self) -> ScheduledSyncRunSlot:
        return ScheduledSyncRunSlot(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            window_days=self.window_days,
            grace_days=self.grace_days,
            amount=self.amount,
            watermark=self.watermark,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_sync_run_slot(code: str, label: str) -> ScheduledSyncRunSlot:
    """Starts a scheduled sync run slot in status proposed."""
    return ScheduledSyncRunSlot(
        code=code,
        label=label,
        pinned=False,
        window_days=0,
        grace_days=0,
        amount=0.0,
        watermark=0,
        revision=0,
        status=ScheduledSyncRunSlotStatus.PROPOSED,
    )


class ScheduledSyncRunSlotRule(Protocol):
    """A rule a scheduled sync run slot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSyncRunSlot) -> list[str]: ...


@dataclass
class ScheduledSyncRunSlotRequiredCodeRule:
    message: str

    def check(self, item: ScheduledSyncRunSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSyncRunSlotCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledSyncRunSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSyncRunSlotAmountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledSyncRunSlot) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledSyncRunSlotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledSyncRunSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class ScheduledSyncRunSlotValidator:
    """Runs every rule of a scheduled sync run slot."""

    rules: list[ScheduledSyncRunSlotRule]

    def validate(self, item: ScheduledSyncRunSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSyncRunSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSyncRunSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_sync_run_slot_validator() -> ScheduledSyncRunSlotValidator:
    return ScheduledSyncRunSlotValidator(
        rules=[ScheduledSyncRunSlotRequiredCodeRule(message="scheduled sync run slot needs an entry"), ScheduledSyncRunSlotCodeLengthRule(max_length=32), ScheduledSyncRunSlotAmountRangeRule(min=9.9, max=4245.5), ScheduledSyncRunSlotAllowedLabelRule(allowed=["global", "weighted", "regional"])],
    )


class ScheduledSyncRunSlotStore(Protocol):
    """Keeps scheduled sync run slots by code."""

    def find(self, code: str) -> ScheduledSyncRunSlot | None: ...

    def save(self, item: ScheduledSyncRunSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSyncRunSlot]: ...


@dataclass
class MemoryScheduledSyncRunSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSyncRunSlot]
    order: list[str]

    def find(self, code: str) -> ScheduledSyncRunSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSyncRunSlot) -> None:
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

    def list(self) -> list[ScheduledSyncRunSlot]:
        out: list[ScheduledSyncRunSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_sync_run_slot_store() -> ScheduledSyncRunSlotStore:
    return MemoryScheduledSyncRunSlotStore(items={}, order=[])


@dataclass
class CachedScheduledSyncRunSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSyncRunSlotStore
    entries: dict[str, ScheduledSyncRunSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSyncRunSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSyncRunSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSyncRunSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSyncRunSlot]:
        return self.inner.list()


def new_cached_scheduled_sync_run_slot_store(
    inner: MemoryScheduledSyncRunSlotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSyncRunSlotStore:
    return CachedScheduledSyncRunSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSyncRunSlotQuery:
    """Selects scheduled sync run slots. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSyncRunSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSyncRunSlot]) -> list[ScheduledSyncRunSlot]:
        matched: list[ScheduledSyncRunSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_sync_run_slots(
    store: ScheduledSyncRunSlotStore,
    query: ScheduledSyncRunSlotQuery,
) -> list[ScheduledSyncRunSlot]:
    return query.apply(store.list())


class ScheduledSyncRunSlotStep(Protocol):
    """One step of the scheduled sync run slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSyncRunSlot, value: float) -> float: ...


@dataclass
class PercentScheduledSyncRunSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledSyncRunSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledSyncRunSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSyncRunSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledSyncRunSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledSyncRunSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledSyncRunSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSyncRunSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledSyncRunSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledSyncRunSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledSyncRunSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSyncRunSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledSyncRunSlotEngine:
    """Runs the scheduled sync run slot steps in order and keeps a trace of each."""

    steps: list[ScheduledSyncRunSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledSyncRunSlot) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledSyncRunSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_sync_run_slot_engine(flags: Registry) -> ScheduledSyncRunSlotEngine:
    return ScheduledSyncRunSlotEngine(
        steps=[PercentScheduledSyncRunSlotAdjuster(percent=17.3), MinimumScheduledSyncRunSlotAdjuster(minimum=31.9), FlaggedScheduledSyncRunSlotAdjuster(flags=flags, flag="scheduled-sync-run-slot-default", percent=-7.4), RoundingScheduledSyncRunSlotAdjuster(step=0.5), CapScheduledSyncRunSlotAdjuster(cap=44362.0), TieredScheduledSyncRunSlotAdjuster(bounds=[3226.0, 4779.0, 5976.0, 7694.0], rates=[0.95, 0.88, 0.81, 0.97])],
        trace=[],
        floor=1.8,
        ceiling=60880.2,
    )


@dataclass
class ScheduledSyncRunSlotReport:
    """Totals of scheduled sync run slots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_sync_run_slot_report(
    title: str,
    items: list[ScheduledSyncRunSlot],
    clock: Clock,
) -> ScheduledSyncRunSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledSyncRunSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledSyncRunSlotCoordinator:
    """Moves scheduled sync run slots through their life cycle and keeps a journal of what it did."""

    store: ScheduledSyncRunSlotStore
    validator: ScheduledSyncRunSlotValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSyncRunSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled sync run slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSyncRunSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled sync run slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSyncRunSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled sync run slot {code} not found")
        result = self.engine.price(item)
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


def new_scheduled_sync_run_slot_coordinator(
    store: ScheduledSyncRunSlotStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledSyncRunSlotCoordinator:
    return ScheduledSyncRunSlotCoordinator(
        store=store,
        validator=default_scheduled_sync_run_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_sync_run_slot_engine(flags),
    )


def scheduled_sync_run_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def scheduled_sync_run_slot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
