"""Legacy warehouse credit slots: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacyWarehouseCreditSlotStatus(StrEnum):
    """Where a legacy warehouse credit slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyWarehouseCreditSlot:
    """A legacy warehouse credit slot as the warehouse credit team keeps it."""

    code: str
    name: str
    ratio: float
    freshness_hours: int
    starts_at: int
    threshold: float
    description: str
    external_ref: str
    feature_name: str
    capacity: int
    status: LegacyWarehouseCreditSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyWarehouseCreditSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyWarehouseCreditSlotStatus) -> bool:
        match self.status:
            case LegacyWarehouseCreditSlotStatus.OPEN:
                match next_:
                    case LegacyWarehouseCreditSlotStatus.RESOLVED:
                        return True
                return False
            case LegacyWarehouseCreditSlotStatus.IN_REVIEW:
                match next_:
                    case LegacyWarehouseCreditSlotStatus.REOPENED | LegacyWarehouseCreditSlotStatus.ARCHIVED:
                        return True
                return False
            case LegacyWarehouseCreditSlotStatus.RESOLVED:
                return next_ == LegacyWarehouseCreditSlotStatus.REOPENED
            case LegacyWarehouseCreditSlotStatus.REOPENED:
                match next_:
                    case LegacyWarehouseCreditSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyWarehouseCreditSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy warehouse credit slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy warehouse credit slot'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.starts_at), 2)

    def copy(self) -> LegacyWarehouseCreditSlot:
        return LegacyWarehouseCreditSlot(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            threshold=self.threshold,
            description=self.description,
            external_ref=self.external_ref,
            feature_name=self.feature_name,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_warehouse_credit_slot(code: str, name: str) -> LegacyWarehouseCreditSlot:
    """Starts a legacy warehouse credit slot in status open."""
    return LegacyWarehouseCreditSlot(
        code=code,
        name=name,
        ratio=0.0,
        freshness_hours=0,
        starts_at=0,
        threshold=0.0,
        description="",
        external_ref="",
        feature_name="",
        capacity=0,
        status=LegacyWarehouseCreditSlotStatus.OPEN,
    )


class LegacyWarehouseCreditSlotRule(Protocol):
    """A rule a legacy warehouse credit slot must pass. Check returns its problems, or none."""

    def check(self, item: LegacyWarehouseCreditSlot) -> list[str]: ...


@dataclass
class LegacyWarehouseCreditSlotCodePrefixRule:
    prefix: str

    def check(self, item: LegacyWarehouseCreditSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyWarehouseCreditSlotFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LegacyWarehouseCreditSlot) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class LegacyWarehouseCreditSlotExternalRefLengthRule:
    max_length: int

    def check(self, item: LegacyWarehouseCreditSlot) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyWarehouseCreditSlotRequiredCodeRule:
    message: str

    def check(self, item: LegacyWarehouseCreditSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditSlotValidator:
    """Runs every rule of a legacy warehouse credit slot."""

    rules: list[LegacyWarehouseCreditSlotRule]

    def validate(self, item: LegacyWarehouseCreditSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyWarehouseCreditSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyWarehouseCreditSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_warehouse_credit_slot_validator() -> LegacyWarehouseCreditSlotValidator:
    return LegacyWarehouseCreditSlotValidator(
        rules=[LegacyWarehouseCreditSlotCodePrefixRule(prefix="OPS"), LegacyWarehouseCreditSlotFreshnessHoursRangeRule(min=120, max=255), LegacyWarehouseCreditSlotExternalRefLengthRule(max_length=1000), LegacyWarehouseCreditSlotRequiredCodeRule(message="legacy warehouse credit slot needs an entry")],
    )


class LegacyWarehouseCreditSlotStore(Protocol):
    """Keeps legacy warehouse credit slots by code."""

    def find(self, code: str) -> LegacyWarehouseCreditSlot | None: ...

    def save(self, item: LegacyWarehouseCreditSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyWarehouseCreditSlot]: ...


@dataclass
class MemoryLegacyWarehouseCreditSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyWarehouseCreditSlot]
    order: list[str]

    def find(self, code: str) -> LegacyWarehouseCreditSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyWarehouseCreditSlot) -> None:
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

    def list(self) -> list[LegacyWarehouseCreditSlot]:
        out: list[LegacyWarehouseCreditSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_warehouse_credit_slot_store() -> LegacyWarehouseCreditSlotStore:
    return MemoryLegacyWarehouseCreditSlotStore(items={}, order=[])


@dataclass
class CachedLegacyWarehouseCreditSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyWarehouseCreditSlotStore
    entries: dict[str, LegacyWarehouseCreditSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyWarehouseCreditSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyWarehouseCreditSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyWarehouseCreditSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyWarehouseCreditSlot]:
        return self.inner.list()


def new_cached_legacy_warehouse_credit_slot_store(
    inner: MemoryLegacyWarehouseCreditSlotStore,
    ttl: int,
    clock: Clock,
) -> LegacyWarehouseCreditSlotStore:
    return CachedLegacyWarehouseCreditSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyWarehouseCreditSlotQuery:
    """Selects legacy warehouse credit slots. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyWarehouseCreditSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyWarehouseCreditSlot]) -> list[LegacyWarehouseCreditSlot]:
        matched: list[LegacyWarehouseCreditSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_warehouse_credit_slots(
    store: LegacyWarehouseCreditSlotStore,
    query: LegacyWarehouseCreditSlotQuery,
) -> list[LegacyWarehouseCreditSlot]:
    return query.apply(store.list())


class LegacyWarehouseCreditSlotFactor(Protocol):
    """One step of the legacy warehouse credit slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyWarehouseCreditSlot, value: float) -> float: ...


@dataclass
class FlaggedLegacyWarehouseCreditSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyWarehouseCreditSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyWarehouseCreditSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyWarehouseCreditSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyWarehouseCreditSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyWarehouseCreditSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameLegacyWarehouseCreditSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyWarehouseCreditSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyWarehouseCreditSlotEngine:
    """Runs the legacy warehouse credit slot steps in order and keeps a trace of each."""

    steps: list[LegacyWarehouseCreditSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyWarehouseCreditSlot) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[LegacyWarehouseCreditSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_warehouse_credit_slot_engine(flags: Registry) -> LegacyWarehouseCreditSlotEngine:
    return LegacyWarehouseCreditSlotEngine(
        steps=[FlaggedLegacyWarehouseCreditSlotAdjuster(flags=flags, flag="legacy-warehouse-credit-slot-scheduled", percent=-8.1), CapLegacyWarehouseCreditSlotAdjuster(cap=47900.0), RoundingLegacyWarehouseCreditSlotAdjuster(step=0.25), NameLegacyWarehouseCreditSlotAdjuster(factors={"east": 0.96, "west": 0.93})],
        trace=[],
        floor=0.1,
        ceiling=49207.4,
    )


@dataclass
class LegacyWarehouseCreditSlotView:
    """How screens and exports show a legacy warehouse credit slot."""

    code: str
    name: str
    ratio: str
    freshness_hours: str
    starts_at: str
    threshold: str
    description_text: str
    external_ref_text: str
    feature_name: str
    capacity_text: str
    status_label: str


def to_legacy_warehouse_credit_slot_view(item: LegacyWarehouseCreditSlot) -> LegacyWarehouseCreditSlotView:
    return LegacyWarehouseCreditSlotView(
        code=item.code,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        starts_at=str(item.starts_at),
        threshold=format(item.threshold, ".2f"),
        description_text=item.description,
        external_ref_text=item.external_ref,
        feature_name=item.feature_name,
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_warehouse_credit_slot_views(
    items: list[LegacyWarehouseCreditSlot],
) -> list[LegacyWarehouseCreditSlotView]:
    views: list[LegacyWarehouseCreditSlotView] = []
    for item in items:
        views.append(to_legacy_warehouse_credit_slot_view(item))
    return views


def sum_legacy_warehouse_credit_slot_view(view: LegacyWarehouseCreditSlotView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_starts_at = int(view.starts_at)
    return parsed_ratio + float(parsed_freshness_hours) + float(parsed_starts_at)


@dataclass
class LegacyWarehouseCreditSlotCoordinator:
    """Moves legacy warehouse credit slots through their life cycle and keeps a journal of what it did."""

    store: LegacyWarehouseCreditSlotStore
    validator: LegacyWarehouseCreditSlotValidator
    clock: Clock
    journal: list[str]
    engine: LegacyWarehouseCreditSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyWarehouseCreditSlotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyWarehouseCreditSlotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_warehouse_credit_slot_coordinator(
    store: LegacyWarehouseCreditSlotStore,
    clock: Clock,
    flags: Registry,
) -> LegacyWarehouseCreditSlotCoordinator:
    return LegacyWarehouseCreditSlotCoordinator(
        store=store,
        validator=default_legacy_warehouse_credit_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_warehouse_credit_slot_engine(flags),
    )


def legacy_warehouse_credit_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_legacy_warehouse_credit_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
