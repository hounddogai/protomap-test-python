"""Pending steward slots: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingStewardSlotStatus(StrEnum):
    """Where a pending steward slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingStewardSlot:
    """A pending steward slot. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    version: int
    timezone: str
    batch_size: int
    maximum: float
    attributes: dict[str, str]
    sample_rate: float
    status: PendingStewardSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingStewardSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingStewardSlotStatus) -> bool:
        match self.status:
            case PendingStewardSlotStatus.REQUESTED:
                return next_ == PendingStewardSlotStatus.GRANTED or next_ == PendingStewardSlotStatus.EXPIRED
            case PendingStewardSlotStatus.GRANTED:
                match next_:
                    case PendingStewardSlotStatus.REVOKED | PendingStewardSlotStatus.EXPIRED:
                        return True
                return False
            case PendingStewardSlotStatus.REVOKED:
                match next_:
                    case PendingStewardSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingStewardSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending steward slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(self.sample_rate * float(self.batch_size), 2)

    def copy(self) -> PendingStewardSlot:
        return PendingStewardSlot(
            code=self.code,
            title=self.title,
            currency=self.currency,
            version=self.version,
            timezone=self.timezone,
            batch_size=self.batch_size,
            maximum=self.maximum,
            attributes=self.attributes,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_steward_slot(code: str, title: str) -> PendingStewardSlot:
    """Starts a pending steward slot in status requested."""
    return PendingStewardSlot(
        code=code,
        title=title,
        currency="",
        version=0,
        timezone="",
        batch_size=0,
        maximum=0.0,
        attributes={},
        sample_rate=0.0,
        status=PendingStewardSlotStatus.REQUESTED,
    )


class PendingStewardSlotRule(Protocol):
    """A rule a pending steward slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingStewardSlot) -> list[str]: ...


@dataclass
class PendingStewardSlotCodePrefixRule:
    prefix: str

    def check(self, item: PendingStewardSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingStewardSlotRequiredCurrencyRule:
    message: str

    def check(self, item: PendingStewardSlot) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingStewardSlotAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingStewardSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class PendingStewardSlotBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PendingStewardSlot) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class PendingStewardSlotMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PendingStewardSlot) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class PendingStewardSlotValidator:
    """Runs every rule of a pending steward slot."""

    rules: list[PendingStewardSlotRule]

    def validate(self, item: PendingStewardSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingStewardSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingStewardSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_steward_slot_validator() -> PendingStewardSlotValidator:
    return PendingStewardSlotValidator(
        rules=[PendingStewardSlotCodePrefixRule(prefix="X"), PendingStewardSlotRequiredCurrencyRule(message="pending steward slot needs a value"), PendingStewardSlotAllowedTitleRule(allowed=["primary", "adaptive", "capped"]), PendingStewardSlotBatchSizeRangeRule(min=80, max=86400), PendingStewardSlotMaximumRangeRule(min=0.5, max=4729.5)],
    )


class PendingStewardSlotStore(Protocol):
    """Keeps pending steward slots by code."""

    def find(self, code: str) -> PendingStewardSlot | None: ...

    def save(self, item: PendingStewardSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingStewardSlot]: ...


@dataclass
class MemoryPendingStewardSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingStewardSlot]
    order: list[str]

    def find(self, code: str) -> PendingStewardSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingStewardSlot) -> None:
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

    def list(self) -> list[PendingStewardSlot]:
        out: list[PendingStewardSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_steward_slot_store() -> PendingStewardSlotStore:
    return MemoryPendingStewardSlotStore(items={}, order=[])


@dataclass
class CachedPendingStewardSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingStewardSlotStore
    entries: dict[str, PendingStewardSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingStewardSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingStewardSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingStewardSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingStewardSlot]:
        return self.inner.list()


def new_cached_pending_steward_slot_store(
    inner: MemoryPendingStewardSlotStore,
    ttl: int,
    clock: Clock,
) -> PendingStewardSlotStore:
    return CachedPendingStewardSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingStewardSlotQuery:
    """Selects pending steward slots. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingStewardSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingStewardSlot]) -> list[PendingStewardSlot]:
        matched: list[PendingStewardSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_steward_slots(
    store: PendingStewardSlotStore,
    query: PendingStewardSlotQuery,
) -> list[PendingStewardSlot]:
    return query.apply(store.list())


class PendingStewardSlotFactor(Protocol):
    """One step of the pending steward slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingStewardSlot, value: float) -> float: ...


@dataclass
class PercentPendingStewardSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingStewardSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingStewardSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingStewardSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingStewardSlotSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: PendingStewardSlot, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class PendingStewardSlotEngine:
    """Runs the pending steward slot steps in order and keeps a trace of each."""

    steps: list[PendingStewardSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingStewardSlot) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[PendingStewardSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_steward_slot_engine() -> PendingStewardSlotEngine:
    return PendingStewardSlotEngine(
        steps=[PercentPendingStewardSlotAdjuster(percent=3.6), MinimumPendingStewardSlotAdjuster(minimum=28.3), PendingStewardSlotSampleRateOffsetAdjuster(weight=0.08)],
        trace=[],
        floor=0.9,
        ceiling=73720.0,
    )


@dataclass
class PendingStewardSlotReport:
    """Totals of pending steward slots by title."""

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


def build_pending_steward_slot_report(
    title: str,
    items: list[PendingStewardSlot],
    clock: Clock,
) -> PendingStewardSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return PendingStewardSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingStewardSlotWorkflow:
    """Moves pending steward slots through their life cycle and keeps a journal of what it did."""

    store: PendingStewardSlotStore
    validator: PendingStewardSlotValidator
    clock: Clock
    journal: list[str]
    engine: PendingStewardSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending steward slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingStewardSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending steward slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingStewardSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending steward slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_pending_steward_slot_workflow(store: PendingStewardSlotStore, clock: Clock) -> PendingStewardSlotWorkflow:
    return PendingStewardSlotWorkflow(
        store=store,
        validator=default_pending_steward_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_steward_slot_engine(),
    )


def merge_pending_steward_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_steward_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_steward_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
