"""Capped throttle groups: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.preference.backfill_bundle import normalize_backfill_bundle_code
from acme_data.domains.ingestion.backfill.preference.fallback_backfill_ledger import FallbackBackfillLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedThrottleGroupStatus(StrEnum):
    """Where a capped throttle group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedThrottleGroup:
    """The record of a capped throttle group and its current status."""

    code: str
    title: str
    description: str
    active: bool
    watermark: int
    cost: float
    ceiling: float
    ends_at: int
    sequence: int
    status: CappedThrottleGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedThrottleGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedThrottleGroupStatus) -> bool:
        match self.status:
            case CappedThrottleGroupStatus.DRAFT:
                match next_:
                    case CappedThrottleGroupStatus.ACTIVE | CappedThrottleGroupStatus.CLOSED:
                        return True
                return False
            case CappedThrottleGroupStatus.PENDING:
                match next_:
                    case CappedThrottleGroupStatus.SUSPENDED:
                        return True
                return False
            case CappedThrottleGroupStatus.ACTIVE:
                match next_:
                    case CappedThrottleGroupStatus.SUSPENDED | CappedThrottleGroupStatus.CLOSED:
                        return True
                return False
            case CappedThrottleGroupStatus.SUSPENDED:
                match next_:
                    case CappedThrottleGroupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedThrottleGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped throttle group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'capped throttle group'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.ends_at) * self.cost, 2)

    def copy(self) -> CappedThrottleGroup:
        return CappedThrottleGroup(
            code=self.code,
            title=self.title,
            description=self.description,
            active=self.active,
            watermark=self.watermark,
            cost=self.cost,
            ceiling=self.ceiling,
            ends_at=self.ends_at,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_throttle_group(code: str, title: str) -> CappedThrottleGroup:
    """Starts a capped throttle group in status draft."""
    return CappedThrottleGroup(
        code=code,
        title=title,
        description="",
        active=False,
        watermark=0,
        cost=0.0,
        ceiling=0.0,
        ends_at=0,
        sequence=0,
        status=CappedThrottleGroupStatus.DRAFT,
    )


class CappedThrottleGroupRule(Protocol):
    """A rule a capped throttle group must pass. Check returns its problems, or none."""

    def check(self, item: CappedThrottleGroup) -> list[str]: ...


@dataclass
class CappedThrottleGroupRequiredTitleRule:
    message: str

    def check(self, item: CappedThrottleGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedThrottleGroupCodePrefixRule:
    prefix: str

    def check(self, item: CappedThrottleGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedThrottleGroupTitleLengthRule:
    max_length: int

    def check(self, item: CappedThrottleGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedThrottleGroupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedThrottleGroup) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedThrottleGroupCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CappedThrottleGroup) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class CappedThrottleGroupValidator:
    """Runs every rule of a capped throttle group."""

    rules: list[CappedThrottleGroupRule]

    def validate(self, item: CappedThrottleGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedThrottleGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedThrottleGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_throttle_group_validator() -> CappedThrottleGroupValidator:
    return CappedThrottleGroupValidator(
        rules=[CappedThrottleGroupRequiredTitleRule(message="capped throttle group needs a value"), CappedThrottleGroupCodePrefixRule(prefix="ACM"), CappedThrottleGroupTitleLengthRule(max_length=64), CappedThrottleGroupEndsAtRangeRule(min=255, max=3600), CappedThrottleGroupCeilingRangeRule(min=5.4, max=89.9)],
    )


class CappedThrottleGroupStore(Protocol):
    """Keeps capped throttle groups by code."""

    def find(self, code: str) -> CappedThrottleGroup | None: ...

    def save(self, item: CappedThrottleGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedThrottleGroup]: ...


@dataclass
class MemoryCappedThrottleGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedThrottleGroup]
    order: list[str]

    def find(self, code: str) -> CappedThrottleGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedThrottleGroup) -> None:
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

    def list(self) -> list[CappedThrottleGroup]:
        out: list[CappedThrottleGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_throttle_group_store() -> CappedThrottleGroupStore:
    return MemoryCappedThrottleGroupStore(items={}, order=[])


@dataclass
class CachedCappedThrottleGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedThrottleGroupStore
    entries: dict[str, CappedThrottleGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedThrottleGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedThrottleGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedThrottleGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedThrottleGroup]:
        return self.inner.list()


def new_cached_capped_throttle_group_store(
    inner: MemoryCappedThrottleGroupStore,
    ttl: int,
    clock: Clock,
) -> CappedThrottleGroupStore:
    return CachedCappedThrottleGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedThrottleGroupQuery:
    """Selects capped throttle groups. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedThrottleGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedThrottleGroup]) -> list[CappedThrottleGroup]:
        matched: list[CappedThrottleGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_throttle_groups(
    store: CappedThrottleGroupStore,
    query: CappedThrottleGroupQuery,
) -> list[CappedThrottleGroup]:
    return query.apply(store.list())


class CappedThrottleGroupModifier(Protocol):
    """One step of the capped throttle group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedThrottleGroup, value: float) -> float: ...


@dataclass
class CapCappedThrottleGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedThrottleGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedThrottleGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedThrottleGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedThrottleGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedThrottleGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedThrottleGroupEngine:
    """Runs the capped throttle group steps in order and keeps a trace of each."""

    steps: list[CappedThrottleGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedThrottleGroup) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[CappedThrottleGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_throttle_group_engine() -> CappedThrottleGroupEngine:
    return CappedThrottleGroupEngine(
        steps=[CapCappedThrottleGroupAdjuster(cap=39276.0), PercentCappedThrottleGroupAdjuster(percent=21.4), MinimumCappedThrottleGroupAdjuster(minimum=5.7)],
        trace=[],
        floor=0.9,
        ceiling=97662.3,
    )


@dataclass
class CappedThrottleGroupView:
    """How screens and exports show a capped throttle group."""

    code: str
    title: str
    description_text: str
    active: str
    watermark: str
    cost: str
    ceiling: str
    ends_at: str
    sequence: str
    status_label: str


def to_capped_throttle_group_view(item: CappedThrottleGroup) -> CappedThrottleGroupView:
    return CappedThrottleGroupView(
        code=item.code,
        title=item.title,
        description_text=item.description,
        active=f"{item.active}",
        watermark=str(item.watermark),
        cost=format(item.cost, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        ends_at=str(item.ends_at),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_capped_throttle_group_views(items: list[CappedThrottleGroup]) -> list[CappedThrottleGroupView]:
    views: list[CappedThrottleGroupView] = []
    for item in items:
        views.append(to_capped_throttle_group_view(item))
    return views


def sum_capped_throttle_group_view(view: CappedThrottleGroupView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_cost = float(view.cost)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_watermark) + parsed_cost + parsed_ceiling


@dataclass
class CappedThrottleGroupDesk:
    """Moves capped throttle groups through their life cycle and keeps a journal of what it did."""

    store: CappedThrottleGroupStore
    validator: CappedThrottleGroupValidator
    clock: Clock
    journal: list[str]
    engine: CappedThrottleGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped throttle group {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedThrottleGroupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped throttle group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedThrottleGroupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped throttle group {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_throttle_group_desk(store: CappedThrottleGroupStore, clock: Clock) -> CappedThrottleGroupDesk:
    return CappedThrottleGroupDesk(
        store=store,
        validator=default_capped_throttle_group_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_throttle_group_engine(),
    )


def capped_throttle_group_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_capped_throttle_group(score: float) -> str:
    """Names the band a capped throttle group score falls in."""
    if score < 25.3:
        return "high"
    if score < 65.2:
        return "elevated"
    return "medium"


def summarize_fallback_backfill_ledgers_for_group(items: list[FallbackBackfillLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_throttle_groups_from_ledger(items: list[FallbackBackfillLedger]) -> list[CappedThrottleGroup]:
    out: list[CappedThrottleGroup] = []
    for item in items:
        derived = new_capped_throttle_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_capped_throttle_group_extra(item: CappedThrottleGroup) -> str:
    return normalize_backfill_bundle_code(item.code)
