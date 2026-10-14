"""Quarantine slots: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineSlotStatus(StrEnum):
    """Where a quarantine slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QuarantineSlot:
    """One quarantine slot, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    freshness_hours: int
    starts_at: int
    weight: float
    grace_days: int
    bytes_scanned: int
    segment: str
    rate: float
    dataset_id: str
    status: QuarantineSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineSlotStatus) -> bool:
        match self.status:
            case QuarantineSlotStatus.REQUESTED:
                match next_:
                    case QuarantineSlotStatus.EXPIRED:
                        return True
                return False
            case QuarantineSlotStatus.GRANTED:
                match next_:
                    case QuarantineSlotStatus.REVOKED | QuarantineSlotStatus.EXPIRED:
                        return True
                return False
            case QuarantineSlotStatus.REVOKED:
                return next_ == QuarantineSlotStatus.EXPIRED
        return False

    def move_to(self, next_: QuarantineSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.bytes_scanned) - self.weight, 2)

    def copy(self) -> QuarantineSlot:
        return QuarantineSlot(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            weight=self.weight,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            rate=self.rate,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_quarantine_slot(code: str, title: str) -> QuarantineSlot:
    """Starts a quarantine slot in status requested."""
    return QuarantineSlot(
        code=code,
        title=title,
        reviewer="",
        freshness_hours=0,
        starts_at=0,
        weight=0.0,
        grace_days=0,
        bytes_scanned=0,
        segment="",
        rate=0.0,
        dataset_id="",
        status=QuarantineSlotStatus.REQUESTED,
    )


class QuarantineSlotRule(Protocol):
    """A rule a quarantine slot must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineSlot) -> list[str]: ...


@dataclass
class QuarantineSlotReviewerLengthRule:
    max_length: int

    def check(self, item: QuarantineSlot) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineSlotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineSlot) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineSlotStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineSlot) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class QuarantineSlotAllowedTitleRule:
    allowed: list[str]

    def check(self, item: QuarantineSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class QuarantineSlotCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineSlotValidator:
    """Runs every rule of a quarantine slot."""

    rules: list[QuarantineSlotRule]

    def validate(self, item: QuarantineSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_slot_validator() -> QuarantineSlotValidator:
    return QuarantineSlotValidator(
        rules=[QuarantineSlotReviewerLengthRule(max_length=120), QuarantineSlotGraceDaysRangeRule(min=1000, max=3600), QuarantineSlotStartsAtRangeRule(min=32, max=86400), QuarantineSlotAllowedTitleRule(allowed=["pending", "strict"]), QuarantineSlotCodePrefixRule(prefix="Q")],
    )


class QuarantineSlotStore(Protocol):
    """Keeps quarantine slots by code."""

    def find(self, code: str) -> QuarantineSlot | None: ...

    def save(self, item: QuarantineSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineSlot]: ...


@dataclass
class MemoryQuarantineSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineSlot]
    order: list[str]

    def find(self, code: str) -> QuarantineSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineSlot) -> None:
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

    def list(self) -> list[QuarantineSlot]:
        out: list[QuarantineSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_slot_store() -> QuarantineSlotStore:
    return MemoryQuarantineSlotStore(items={}, order=[])


@dataclass
class CachedQuarantineSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineSlotStore
    entries: dict[str, QuarantineSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineSlot]:
        return self.inner.list()


def new_cached_quarantine_slot_store(
    inner: MemoryQuarantineSlotStore,
    ttl: int,
    clock: Clock,
) -> QuarantineSlotStore:
    return CachedQuarantineSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineSlotQuery:
    """Selects quarantine slots. Empty fields match all."""

    segment: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineSlot]) -> list[QuarantineSlot]:
        matched: list[QuarantineSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_slots(store: QuarantineSlotStore, query: QuarantineSlotQuery) -> list[QuarantineSlot]:
    return query.apply(store.list())


class QuarantineSlotFactor(Protocol):
    """One step of the quarantine slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineSlot, value: float) -> float: ...


@dataclass
class PercentQuarantineSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQuarantineSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQuarantineSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedQuarantineSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQuarantineSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumQuarantineSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QuarantineSlotEngine:
    """Runs the quarantine slot steps in order and keeps a trace of each."""

    steps: list[QuarantineSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QuarantineSlot) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[QuarantineSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_quarantine_slot_engine(flags: Registry) -> QuarantineSlotEngine:
    return QuarantineSlotEngine(
        steps=[PercentQuarantineSlotAdjuster(percent=3.1), CapQuarantineSlotAdjuster(cap=20820.0), TieredQuarantineSlotAdjuster(bounds=[3677.0, 4849.0, 8889.0], rates=[1.18, 1.17, 0.85]), FlaggedQuarantineSlotAdjuster(flags=flags, flag="quarantine-slot-capped", percent=3.4), RoundingQuarantineSlotAdjuster(step=5.0), MinimumQuarantineSlotAdjuster(minimum=40.3)],
        trace=[],
        floor=0.6,
        ceiling=2847.7,
    )


@dataclass
class QuarantineSlotView:
    """How screens and exports show a quarantine slot."""

    code: str
    title: str
    reviewer_text: str
    freshness_hours_text: str
    starts_at: str
    weight_text: str
    grace_days: str
    bytes_scanned_text: str
    segment: str
    rate: str
    dataset_id: str
    status_label: str


def to_quarantine_slot_view(item: QuarantineSlot) -> QuarantineSlotView:
    return QuarantineSlotView(
        code=item.code,
        title=item.title,
        reviewer_text=item.reviewer,
        freshness_hours_text=str(item.freshness_hours),
        starts_at=str(item.starts_at),
        weight_text=format(item.weight, ".2f"),
        grace_days=str(item.grace_days),
        bytes_scanned_text=str(item.bytes_scanned),
        segment=item.segment,
        rate=format(item.rate, ".2f"),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_slot_views(items: list[QuarantineSlot]) -> list[QuarantineSlotView]:
    views: list[QuarantineSlotView] = []
    for item in items:
        views.append(to_quarantine_slot_view(item))
    return views


def sum_quarantine_slot_view(view: QuarantineSlotView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_starts_at = int(view.starts_at)
    parsed_weight = float(view.weight_text)
    return float(parsed_freshness_hours) + float(parsed_starts_at) + parsed_weight


@dataclass
class QuarantineSlotReport:
    """Totals of quarantine slots by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_quarantine_slot_report(title: str, items: list[QuarantineSlot], clock: Clock) -> QuarantineSlotReport:
    groups: dict[str, list[QuarantineSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return QuarantineSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineSlotService:
    """Moves quarantine slots through their life cycle and keeps a journal of what it did."""

    store: QuarantineSlotStore
    validator: QuarantineSlotValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_quarantine_slot_service(store: QuarantineSlotStore, clock: Clock, flags: Registry) -> QuarantineSlotService:
    return QuarantineSlotService(
        store=store,
        validator=default_quarantine_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_slot_engine(flags),
    )


def quarantine_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41823.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41823.0:
            break
        spent += amount
        accepted += 1
    return accepted


def quarantine_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def quarantine_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def quarantine_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
