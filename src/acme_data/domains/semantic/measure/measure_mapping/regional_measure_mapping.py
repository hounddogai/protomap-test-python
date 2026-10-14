"""Regional measure mappings: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.score.manual_join_path_template import ManualJoinPathTemplate
from acme_data.domains.semantic.join_path.score.scheduled_join_path_score import scheduled_join_path_score_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalMeasureMappingStatus(StrEnum):
    """Where a regional measure mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalMeasureMapping:
    """A regional measure mapping. Its code is unique within a tenant."""

    code: str
    label: str
    created_at: int
    notes: str
    pinned: bool
    active: bool
    status: RegionalMeasureMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMeasureMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalMeasureMappingStatus) -> bool:
        match self.status:
            case RegionalMeasureMappingStatus.PROPOSED:
                match next_:
                    case RegionalMeasureMappingStatus.APPROVED | RegionalMeasureMappingStatus.WITHDRAWN:
                        return True
                return False
            case RegionalMeasureMappingStatus.APPROVED:
                return next_ == RegionalMeasureMappingStatus.REJECTED
            case RegionalMeasureMappingStatus.REJECTED:
                match next_:
                    case RegionalMeasureMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalMeasureMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional measure mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> RegionalMeasureMapping:
        return RegionalMeasureMapping(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            notes=self.notes,
            pinned=self.pinned,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_measure_mapping(code: str, label: str) -> RegionalMeasureMapping:
    """Starts a regional measure mapping in status proposed."""
    return RegionalMeasureMapping(
        code=code,
        label=label,
        created_at=0,
        notes="",
        pinned=False,
        active=False,
        status=RegionalMeasureMappingStatus.PROPOSED,
    )


class RegionalMeasureMappingRule(Protocol):
    """A rule a regional measure mapping must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMeasureMapping) -> list[str]: ...


@dataclass
class RegionalMeasureMappingPinnedGuardRule:
    limit: int

    def check(self, item: RegionalMeasureMapping) -> list[str]:
        if item.pinned and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RegionalMeasureMappingCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalMeasureMapping) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class RegionalMeasureMappingRequiredNotesRule:
    message: str

    def check(self, item: RegionalMeasureMapping) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureMappingRequiredLabelRule:
    message: str

    def check(self, item: RegionalMeasureMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureMappingCodeLengthRule:
    max_length: int

    def check(self, item: RegionalMeasureMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMeasureMappingRequiredCodeRule:
    message: str

    def check(self, item: RegionalMeasureMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureMappingValidator:
    """Runs every rule of a regional measure mapping."""

    rules: list[RegionalMeasureMappingRule]

    def validate(self, item: RegionalMeasureMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMeasureMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMeasureMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_measure_mapping_validator() -> RegionalMeasureMappingValidator:
    return RegionalMeasureMappingValidator(
        rules=[RegionalMeasureMappingPinnedGuardRule(limit=1000), RegionalMeasureMappingCreatedAtRangeRule(min=16, max=120), RegionalMeasureMappingRequiredNotesRule(message="regional measure mapping needs an entry"), RegionalMeasureMappingRequiredLabelRule(message="regional measure mapping needs a value"), RegionalMeasureMappingCodeLengthRule(max_length=255), RegionalMeasureMappingRequiredCodeRule(message="regional measure mapping needs a value")],
    )


class RegionalMeasureMappingStore(Protocol):
    """Keeps regional measure mappings by code."""

    def find(self, code: str) -> RegionalMeasureMapping | None: ...

    def save(self, item: RegionalMeasureMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMeasureMapping]: ...


@dataclass
class MemoryRegionalMeasureMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMeasureMapping]
    order: list[str]

    def find(self, code: str) -> RegionalMeasureMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMeasureMapping) -> None:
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

    def list(self) -> list[RegionalMeasureMapping]:
        out: list[RegionalMeasureMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_measure_mapping_store() -> RegionalMeasureMappingStore:
    return MemoryRegionalMeasureMappingStore(items={}, order=[])


@dataclass
class CachedRegionalMeasureMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMeasureMappingStore
    entries: dict[str, RegionalMeasureMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMeasureMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMeasureMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMeasureMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMeasureMapping]:
        return self.inner.list()


def new_cached_regional_measure_mapping_store(
    inner: MemoryRegionalMeasureMappingStore,
    ttl: int,
    clock: Clock,
) -> RegionalMeasureMappingStore:
    return CachedRegionalMeasureMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMeasureMappingQuery:
    """Selects regional measure mappings. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMeasureMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMeasureMapping]) -> list[RegionalMeasureMapping]:
        matched: list[RegionalMeasureMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_measure_mappings(
    store: RegionalMeasureMappingStore,
    query: RegionalMeasureMappingQuery,
) -> list[RegionalMeasureMapping]:
    return query.apply(store.list())


class RegionalMeasureMappingAdjuster(Protocol):
    """One step of the regional measure mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMeasureMapping, value: float) -> float: ...


@dataclass
class RoundingRegionalMeasureMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMeasureMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalMeasureMappingCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: RegionalMeasureMapping, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class LabelRegionalMeasureMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalMeasureMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalMeasureMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalMeasureMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalMeasureMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalMeasureMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalMeasureMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMeasureMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalMeasureMappingEngine:
    """Runs the regional measure mapping steps in order and keeps a trace of each."""

    steps: list[RegionalMeasureMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalMeasureMapping) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalMeasureMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_measure_mapping_engine(flags: Registry) -> RegionalMeasureMappingEngine:
    return RegionalMeasureMappingEngine(
        steps=[RoundingRegionalMeasureMappingAdjuster(step=0.25), RegionalMeasureMappingCreatedAtOffsetAdjuster(weight=0.74), LabelRegionalMeasureMappingAdjuster(factors={"north": 1.27}), FlaggedRegionalMeasureMappingAdjuster(flags=flags, flag="regional-measure-mapping-fallback", percent=2.4), CapRegionalMeasureMappingAdjuster(cap=11582.0), TieredRegionalMeasureMappingAdjuster(bounds=[715.0, 1449.0, 1464.0, 5326.0], rates=[1.0, 0.97, 1.13, 0.86])],
        trace=[],
        floor=2.9,
        ceiling=87816.1,
    )


@dataclass
class RegionalMeasureMappingView:
    """How screens and exports show a regional measure mapping."""

    code_text: str
    label_text: str
    created_at: str
    notes_text: str
    pinned: str
    active: str
    status_label: str


def to_regional_measure_mapping_view(item: RegionalMeasureMapping) -> RegionalMeasureMappingView:
    return RegionalMeasureMappingView(
        code_text=item.code,
        label_text=item.label,
        created_at=str(item.created_at),
        notes_text=item.notes,
        pinned=f"{item.pinned}",
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_measure_mapping_views(items: list[RegionalMeasureMapping]) -> list[RegionalMeasureMappingView]:
    views: list[RegionalMeasureMappingView] = []
    for item in items:
        views.append(to_regional_measure_mapping_view(item))
    return views


def sum_regional_measure_mapping_view(view: RegionalMeasureMappingView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


@dataclass
class RegionalMeasureMappingDesk:
    """Moves regional measure mappings through their life cycle and keeps a journal of what it did."""

    store: RegionalMeasureMappingStore
    validator: RegionalMeasureMappingValidator
    clock: Clock
    journal: list[str]
    engine: RegionalMeasureMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMeasureMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMeasureMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_measure_mapping_desk(
    store: RegionalMeasureMappingStore,
    clock: Clock,
    flags: Registry,
) -> RegionalMeasureMappingDesk:
    return RegionalMeasureMappingDesk(
        store=store,
        validator=default_regional_measure_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_measure_mapping_engine(flags),
    )


def regional_measure_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_measure_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_manual_join_path_templates_for_mapping(items: list[ManualJoinPathTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_regional_measure_mappings_from_template(
    items: list[ManualJoinPathTemplate],
) -> list[RegionalMeasureMapping]:
    out: list[RegionalMeasureMapping] = []
    for item in items:
        derived = new_regional_measure_mapping(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_regional_measure_mapping(item: RegionalMeasureMapping) -> str:
    return scheduled_join_path_score_bucket(item.measured_value())
