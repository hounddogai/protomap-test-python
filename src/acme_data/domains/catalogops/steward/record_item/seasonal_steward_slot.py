"""Seasonal steward slots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalStewardSlotStatus(StrEnum):
    """Where a seasonal steward slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalStewardSlot:
    """One seasonal steward slot, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    summary: str
    category: str
    tags: list[str]
    rate: float
    limit: int
    pinned: bool
    status: SeasonalStewardSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStewardSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalStewardSlotStatus) -> bool:
        match self.status:
            case SeasonalStewardSlotStatus.PROPOSED:
                match next_:
                    case SeasonalStewardSlotStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalStewardSlotStatus.APPROVED:
                return next_ == SeasonalStewardSlotStatus.REJECTED or next_ == SeasonalStewardSlotStatus.WITHDRAWN
            case SeasonalStewardSlotStatus.REJECTED:
                match next_:
                    case SeasonalStewardSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalStewardSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal steward slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal steward slot'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.rate * float(self.limit), 2)

    def copy(self) -> SeasonalStewardSlot:
        return SeasonalStewardSlot(
            code=self.code,
            title=self.title,
            label=self.label,
            summary=self.summary,
            category=self.category,
            tags=self.tags,
            rate=self.rate,
            limit=self.limit,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_steward_slot(code: str, title: str) -> SeasonalStewardSlot:
    """Starts a seasonal steward slot in status proposed."""
    return SeasonalStewardSlot(
        code=code,
        title=title,
        label="",
        summary="",
        category="",
        tags=[],
        rate=0.0,
        limit=0,
        pinned=False,
        status=SeasonalStewardSlotStatus.PROPOSED,
    )


class SeasonalStewardSlotRule(Protocol):
    """A rule a seasonal steward slot must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStewardSlot) -> list[str]: ...


@dataclass
class SeasonalStewardSlotTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalStewardSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStewardSlotRequiredLabelRule:
    message: str

    def check(self, item: SeasonalStewardSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStewardSlotRequiredCodeRule:
    message: str

    def check(self, item: SeasonalStewardSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStewardSlotValidator:
    """Runs every rule of a seasonal steward slot."""

    rules: list[SeasonalStewardSlotRule]

    def validate(self, item: SeasonalStewardSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalStewardSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStewardSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_steward_slot_validator() -> SeasonalStewardSlotValidator:
    return SeasonalStewardSlotValidator(
        rules=[SeasonalStewardSlotTitleLengthRule(max_length=80), SeasonalStewardSlotRequiredLabelRule(message="seasonal steward slot needs this field"), SeasonalStewardSlotRequiredCodeRule(message="seasonal steward slot needs an entry")],
    )


class SeasonalStewardSlotStore(Protocol):
    """Keeps seasonal steward slots by code."""

    def find(self, code: str) -> SeasonalStewardSlot | None: ...

    def save(self, item: SeasonalStewardSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStewardSlot]: ...


@dataclass
class MemorySeasonalStewardSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStewardSlot]
    order: list[str]

    def find(self, code: str) -> SeasonalStewardSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStewardSlot) -> None:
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

    def list(self) -> list[SeasonalStewardSlot]:
        out: list[SeasonalStewardSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_steward_slot_store() -> SeasonalStewardSlotStore:
    return MemorySeasonalStewardSlotStore(items={}, order=[])


@dataclass
class CachedSeasonalStewardSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStewardSlotStore
    entries: dict[str, SeasonalStewardSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStewardSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStewardSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStewardSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStewardSlot]:
        return self.inner.list()


def new_cached_seasonal_steward_slot_store(
    inner: MemorySeasonalStewardSlotStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStewardSlotStore:
    return CachedSeasonalStewardSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStewardSlotQuery:
    """Selects seasonal steward slots. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStewardSlot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStewardSlot]) -> list[SeasonalStewardSlot]:
        matched: list[SeasonalStewardSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_steward_slots(
    store: SeasonalStewardSlotStore,
    query: SeasonalStewardSlotQuery,
) -> list[SeasonalStewardSlot]:
    return query.apply(store.list())


class SeasonalStewardSlotStep(Protocol):
    """One step of the seasonal steward slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalStewardSlot, value: float) -> float: ...


@dataclass
class MinimumSeasonalStewardSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalStewardSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSeasonalStewardSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalStewardSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalStewardSlotRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: SeasonalStewardSlot, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class SeasonalStewardSlotEngine:
    """Runs the seasonal steward slot steps in order and keeps a trace of each."""

    steps: list[SeasonalStewardSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalStewardSlot) -> float:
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

    def evaluate_all(self, items: list[SeasonalStewardSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_steward_slot_engine() -> SeasonalStewardSlotEngine:
    return SeasonalStewardSlotEngine(
        steps=[MinimumSeasonalStewardSlotAdjuster(minimum=35.0), RoundingSeasonalStewardSlotAdjuster(step=0.25), SeasonalStewardSlotRateOffsetAdjuster(weight=0.83)],
        trace=[],
        floor=1.6,
        ceiling=51190.5,
    )


@dataclass
class SeasonalStewardSlotView:
    """How screens and exports show a seasonal steward slot."""

    code: str
    title_text: str
    label: str
    summary: str
    category: str
    rate: str
    limit: str
    pinned: str
    status_label: str


def to_seasonal_steward_slot_view(item: SeasonalStewardSlot) -> SeasonalStewardSlotView:
    return SeasonalStewardSlotView(
        code=item.code,
        title_text=item.title,
        label=truncate(item.label, 64),
        summary=item.summary,
        category=item.category,
        rate=format(item.rate, ".2f"),
        limit=str(item.limit),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_steward_slot_views(items: list[SeasonalStewardSlot]) -> list[SeasonalStewardSlotView]:
    views: list[SeasonalStewardSlotView] = []
    for item in items:
        views.append(to_seasonal_steward_slot_view(item))
    return views


def sum_seasonal_steward_slot_view(view: SeasonalStewardSlotView) -> float:
    parsed_rate = float(view.rate)
    parsed_limit = int(view.limit)
    return parsed_rate + float(parsed_limit)


@dataclass
class SeasonalStewardSlotService:
    """Moves seasonal steward slots through their life cycle and keeps a journal of what it did."""

    store: SeasonalStewardSlotStore
    validator: SeasonalStewardSlotValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalStewardSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalStewardSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalStewardSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward slot {code} not found")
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


def new_seasonal_steward_slot_service(store: SeasonalStewardSlotStore, clock: Clock) -> SeasonalStewardSlotService:
    return SeasonalStewardSlotService(
        store=store,
        validator=default_seasonal_steward_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_steward_slot_engine(),
    )


def seasonal_steward_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_seasonal_steward_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
