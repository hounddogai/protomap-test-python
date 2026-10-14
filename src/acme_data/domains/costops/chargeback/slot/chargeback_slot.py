"""Chargeback slots: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackSlotStatus(StrEnum):
    """Where a chargeback slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ChargebackSlot:
    """The record of a chargeback slot and its current status."""

    code: str
    name: str
    ceiling: float
    sequence: int
    timezone: str
    external_ref: str
    label: str
    status: ChargebackSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ChargebackSlotStatus) -> bool:
        match self.status:
            case ChargebackSlotStatus.NEW:
                match next_:
                    case ChargebackSlotStatus.DONE:
                        return True
                return False
            case ChargebackSlotStatus.QUEUED:
                return next_ == ChargebackSlotStatus.RUNNING
            case ChargebackSlotStatus.RUNNING:
                match next_:
                    case ChargebackSlotStatus.DONE:
                        return True
                return False
            case ChargebackSlotStatus.DONE:
                return next_ == ChargebackSlotStatus.FAILED
        return False

    def move_to(self, next_: ChargebackSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(self.ceiling - float(self.sequence), 2)

    def copy(self) -> ChargebackSlot:
        return ChargebackSlot(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            sequence=self.sequence,
            timezone=self.timezone,
            external_ref=self.external_ref,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_chargeback_slot(code: str, name: str) -> ChargebackSlot:
    """Starts a chargeback slot in status new."""
    return ChargebackSlot(
        code=code,
        name=name,
        ceiling=0.0,
        sequence=0,
        timezone="",
        external_ref="",
        label="",
        status=ChargebackSlotStatus.NEW,
    )


class ChargebackSlotRule(Protocol):
    """A rule a chargeback slot must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackSlot) -> list[str]: ...


@dataclass
class ChargebackSlotRequiredExternalRefRule:
    message: str

    def check(self, item: ChargebackSlot) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackSlotSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackSlot) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackSlotRequiredNameRule:
    message: str

    def check(self, item: ChargebackSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class ChargebackSlotValidator:
    """Runs every rule of a chargeback slot."""

    rules: list[ChargebackSlotRule]

    def validate(self, item: ChargebackSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_slot_validator() -> ChargebackSlotValidator:
    return ChargebackSlotValidator(
        rules=[ChargebackSlotRequiredExternalRefRule(message="chargeback slot needs an entry"), ChargebackSlotSequenceRangeRule(min=120, max=255), ChargebackSlotRequiredNameRule(message="chargeback slot needs this field"), ChargebackSlotAllowedCodeRule(allowed=["tiered", "default", "weighted"])],
    )


class ChargebackSlotStore(Protocol):
    """Keeps chargeback slots by code."""

    def find(self, code: str) -> ChargebackSlot | None: ...

    def save(self, item: ChargebackSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackSlot]: ...


@dataclass
class MemoryChargebackSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackSlot]
    order: list[str]

    def find(self, code: str) -> ChargebackSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackSlot) -> None:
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

    def list(self) -> list[ChargebackSlot]:
        out: list[ChargebackSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_slot_store() -> ChargebackSlotStore:
    return MemoryChargebackSlotStore(items={}, order=[])


@dataclass
class CachedChargebackSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackSlotStore
    entries: dict[str, ChargebackSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackSlot]:
        return self.inner.list()


def new_cached_chargeback_slot_store(
    inner: MemoryChargebackSlotStore,
    ttl: int,
    clock: Clock,
) -> ChargebackSlotStore:
    return CachedChargebackSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackSlotQuery:
    """Selects chargeback slots. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackSlot]) -> list[ChargebackSlot]:
        matched: list[ChargebackSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_slots(store: ChargebackSlotStore, query: ChargebackSlotQuery) -> list[ChargebackSlot]:
    return query.apply(store.list())


class ChargebackSlotModifier(Protocol):
    """One step of the chargeback slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackSlot, value: float) -> float: ...


@dataclass
class TieredChargebackSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentChargebackSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedChargebackSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumChargebackSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChargebackSlotEngine:
    """Runs the chargeback slot steps in order and keeps a trace of each."""

    steps: list[ChargebackSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ChargebackSlot) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ChargebackSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_chargeback_slot_engine(flags: Registry) -> ChargebackSlotEngine:
    return ChargebackSlotEngine(
        steps=[TieredChargebackSlotAdjuster(bounds=[2619.0, 5986.0, 7077.0, 9392.0], rates=[1.02, 1.14, 0.93, 0.89]), PercentChargebackSlotAdjuster(percent=17.7), FlaggedChargebackSlotAdjuster(flags=flags, flag="chargeback-slot-tiered", percent=3.7), MinimumChargebackSlotAdjuster(minimum=2.8)],
        trace=[],
        floor=1.0,
        ceiling=58240.5,
    )


@dataclass
class ChargebackSlotView:
    """How screens and exports show a chargeback slot."""

    code_text: str
    name: str
    ceiling: str
    sequence: str
    timezone: str
    external_ref: str
    label: str
    status_label: str


def to_chargeback_slot_view(item: ChargebackSlot) -> ChargebackSlotView:
    return ChargebackSlotView(
        code_text=item.code,
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        sequence=str(item.sequence),
        timezone=item.timezone,
        external_ref=truncate(item.external_ref, 64),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_slot_views(items: list[ChargebackSlot]) -> list[ChargebackSlotView]:
    views: list[ChargebackSlotView] = []
    for item in items:
        views.append(to_chargeback_slot_view(item))
    return views


def sum_chargeback_slot_view(view: ChargebackSlotView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_sequence = int(view.sequence)
    return parsed_ceiling + float(parsed_sequence)


@dataclass
class ChargebackSlotReport:
    """Totals of chargeback slots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_chargeback_slot_report(title: str, items: list[ChargebackSlot], clock: Clock) -> ChargebackSlotReport:
    groups: dict[str, list[ChargebackSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return ChargebackSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackSlotCoordinator:
    """Moves chargeback slots through their life cycle and keeps a journal of what it did."""

    store: ChargebackSlotStore
    validator: ChargebackSlotValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackSlotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackSlotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback slot {code} not found")
        result = self.engine.compute(item)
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


def new_chargeback_slot_coordinator(
    store: ChargebackSlotStore,
    clock: Clock,
    flags: Registry,
) -> ChargebackSlotCoordinator:
    return ChargebackSlotCoordinator(
        store=store,
        validator=default_chargeback_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_slot_engine(flags),
    )


def probe_chargeback_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("chargeback-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_chargeback_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
