"""Budget slots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BudgetSlotStatus(StrEnum):
    """Where a budget slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BudgetSlot:
    """The record of a budget slot and its current status."""

    code: str
    label: str
    external_ref: str
    threshold: float
    title: str
    freshness_hours: int
    watermark: int
    contact_email: str
    duration_minutes: int
    unit: str
    status: BudgetSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetSlotStatus) -> bool:
        match self.status:
            case BudgetSlotStatus.CREATED:
                return next_ == BudgetSlotStatus.PUBLISHED or next_ == BudgetSlotStatus.RETIRED
            case BudgetSlotStatus.VALIDATED:
                return next_ == BudgetSlotStatus.RETIRED
            case BudgetSlotStatus.PUBLISHED:
                match next_:
                    case BudgetSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'budget slot'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.freshness_hours) + float(self.watermark), 2)

    def copy(self) -> BudgetSlot:
        return BudgetSlot(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            threshold=self.threshold,
            title=self.title,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            contact_email=self.contact_email,
            duration_minutes=self.duration_minutes,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_budget_slot(code: str, label: str) -> BudgetSlot:
    """Starts a budget slot in status created."""
    return BudgetSlot(
        code=code,
        label=label,
        external_ref="",
        threshold=0.0,
        title="",
        freshness_hours=0,
        watermark=0,
        contact_email="",
        duration_minutes=0,
        unit="",
        status=BudgetSlotStatus.CREATED,
    )


class BudgetSlotRule(Protocol):
    """A rule a budget slot must pass. Check returns its problems, or none."""

    def check(self, item: BudgetSlot) -> list[str]: ...


@dataclass
class BudgetSlotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BudgetSlot) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetSlotRequiredLabelRule:
    message: str

    def check(self, item: BudgetSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetSlotWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: BudgetSlot) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetSlotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BudgetSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class BudgetSlotValidator:
    """Runs every rule of a budget slot."""

    rules: list[BudgetSlotRule]

    def validate(self, item: BudgetSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_slot_validator() -> BudgetSlotValidator:
    return BudgetSlotValidator(
        rules=[BudgetSlotDurationMinutesRangeRule(min=32, max=255), BudgetSlotRequiredLabelRule(message="budget slot needs this field"), BudgetSlotWatermarkRangeRule(min=32, max=1000), BudgetSlotAllowedLabelRule(allowed=["legacy", "batched"])],
    )


class BudgetSlotStore(Protocol):
    """Keeps budget slots by code."""

    def find(self, code: str) -> BudgetSlot | None: ...

    def save(self, item: BudgetSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetSlot]: ...


@dataclass
class MemoryBudgetSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetSlot]
    order: list[str]

    def find(self, code: str) -> BudgetSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetSlot) -> None:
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

    def list(self) -> list[BudgetSlot]:
        out: list[BudgetSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_slot_store() -> BudgetSlotStore:
    return MemoryBudgetSlotStore(items={}, order=[])


@dataclass
class CachedBudgetSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetSlotStore
    entries: dict[str, BudgetSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetSlot]:
        return self.inner.list()


def new_cached_budget_slot_store(inner: MemoryBudgetSlotStore, ttl: int, clock: Clock) -> BudgetSlotStore:
    return CachedBudgetSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetSlotQuery:
    """Selects budget slots. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetSlot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetSlot]) -> list[BudgetSlot]:
        matched: list[BudgetSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_slots(store: BudgetSlotStore, query: BudgetSlotQuery) -> list[BudgetSlot]:
    return query.apply(store.list())


class BudgetSlotAdjuster(Protocol):
    """One step of the budget slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetSlot, value: float) -> float: ...


@dataclass
class TieredBudgetSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBudgetSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBudgetSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBudgetSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBudgetSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetSlotThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: BudgetSlot, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class BudgetSlotEngine:
    """Runs the budget slot steps in order and keeps a trace of each."""

    steps: list[BudgetSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetSlot) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[BudgetSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_slot_engine(flags: Registry) -> BudgetSlotEngine:
    return BudgetSlotEngine(
        steps=[TieredBudgetSlotAdjuster(bounds=[24.0, 2594.0, 5760.0, 6253.0], rates=[0.95, 0.81, 0.85, 0.96]), CapBudgetSlotAdjuster(cap=47696.0), FlaggedBudgetSlotAdjuster(flags=flags, flag="budget-slot-default", percent=0.6), RoundingBudgetSlotAdjuster(step=0.5), PercentBudgetSlotAdjuster(percent=-16.2), BudgetSlotThresholdOffsetAdjuster(weight=1.86)],
        trace=[],
        floor=2.4,
        ceiling=55409.0,
    )


@dataclass
class BudgetSlotView:
    """How screens and exports show a budget slot."""

    code: str
    label: str
    external_ref_text: str
    threshold: str
    title_text: str
    freshness_hours_text: str
    watermark: str
    contact_email: str
    duration_minutes: str
    unit: str
    status_label: str


def to_budget_slot_view(item: BudgetSlot) -> BudgetSlotView:
    return BudgetSlotView(
        code=item.code,
        label=item.label,
        external_ref_text=item.external_ref,
        threshold=format(item.threshold, ".2f"),
        title_text=truncate(item.title, 80),
        freshness_hours_text=str(item.freshness_hours),
        watermark=str(item.watermark),
        contact_email=truncate(item.contact_email, 40),
        duration_minutes=str(item.duration_minutes),
        unit=truncate(item.unit, 40),
        status_label=f"{item.status}".upper(),
    )


def to_budget_slot_views(items: list[BudgetSlot]) -> list[BudgetSlotView]:
    views: list[BudgetSlotView] = []
    for item in items:
        views.append(to_budget_slot_view(item))
    return views


def sum_budget_slot_view(view: BudgetSlotView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_watermark = int(view.watermark)
    return parsed_threshold + float(parsed_freshness_hours) + float(parsed_watermark)


@dataclass
class BudgetSlotService:
    """Moves budget slots through their life cycle and keeps a journal of what it did."""

    store: BudgetSlotStore
    validator: BudgetSlotValidator
    clock: Clock
    journal: list[str]
    engine: BudgetSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetSlotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetSlotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget slot {code} not found")
        result = self.engine.run(item)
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


def new_budget_slot_service(store: BudgetSlotStore, clock: Clock, flags: Registry) -> BudgetSlotService:
    return BudgetSlotService(
        store=store,
        validator=default_budget_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_slot_engine(flags),
    )


def budget_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def budget_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_budget_slot(score: float) -> str:
    """Names the band a budget slot score falls in."""
    if score < 9.9:
        return "elevated"
    if score < 24.8:
        return "low"
    return "high"
