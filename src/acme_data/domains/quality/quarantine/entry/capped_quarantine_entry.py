"""Capped quarantine entries: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_slot.default_rule_set_batch import default_rule_set_batch_weight
from acme_data.domains.quality.rule_set.set_slot.rule_set_window import RuleSetWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedQuarantineEntryStatus(StrEnum):
    """Where a capped quarantine entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedQuarantineEntry:
    """A capped quarantine entry. Its code is unique within a tenant."""

    code: str
    title: str
    revision: int
    margin: float
    quantity: int
    pinned: bool
    channel: str
    model_id: str
    priority: int
    notes: str
    description: str
    status: CappedQuarantineEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQuarantineEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedQuarantineEntryStatus) -> bool:
        match self.status:
            case CappedQuarantineEntryStatus.OPEN:
                match next_:
                    case CappedQuarantineEntryStatus.REOPENED | CappedQuarantineEntryStatus.ARCHIVED:
                        return True
                return False
            case CappedQuarantineEntryStatus.IN_REVIEW:
                match next_:
                    case CappedQuarantineEntryStatus.REOPENED:
                        return True
                return False
            case CappedQuarantineEntryStatus.RESOLVED:
                match next_:
                    case CappedQuarantineEntryStatus.REOPENED | CappedQuarantineEntryStatus.ARCHIVED:
                        return True
                return False
            case CappedQuarantineEntryStatus.REOPENED:
                return next_ == CappedQuarantineEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedQuarantineEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped quarantine entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'capped quarantine entry'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.priority) + float(self.revision), 2)

    def copy(self) -> CappedQuarantineEntry:
        return CappedQuarantineEntry(
            code=self.code,
            title=self.title,
            revision=self.revision,
            margin=self.margin,
            quantity=self.quantity,
            pinned=self.pinned,
            channel=self.channel,
            model_id=self.model_id,
            priority=self.priority,
            notes=self.notes,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_quarantine_entry(code: str, title: str) -> CappedQuarantineEntry:
    """Starts a capped quarantine entry in status open."""
    return CappedQuarantineEntry(
        code=code,
        title=title,
        revision=0,
        margin=0.0,
        quantity=0,
        pinned=False,
        channel="",
        model_id="",
        priority=0,
        notes="",
        description="",
        status=CappedQuarantineEntryStatus.OPEN,
    )


class CappedQuarantineEntryRule(Protocol):
    """A rule a capped quarantine entry must pass. Check returns its problems, or none."""

    def check(self, item: CappedQuarantineEntry) -> list[str]: ...


@dataclass
class CappedQuarantineEntryRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CappedQuarantineEntry) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class CappedQuarantineEntryPinnedGuardRule:
    limit: int

    def check(self, item: CappedQuarantineEntry) -> list[str]:
        if item.pinned and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CappedQuarantineEntryChannelLengthRule:
    max_length: int

    def check(self, item: CappedQuarantineEntry) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQuarantineEntryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CappedQuarantineEntry) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class CappedQuarantineEntryPriorityRangeRule:
    min: int
    max: int

    def check(self, item: CappedQuarantineEntry) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class CappedQuarantineEntryValidator:
    """Runs every rule of a capped quarantine entry."""

    rules: list[CappedQuarantineEntryRule]

    def validate(self, item: CappedQuarantineEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedQuarantineEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQuarantineEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_quarantine_entry_validator() -> CappedQuarantineEntryValidator:
    return CappedQuarantineEntryValidator(
        rules=[CappedQuarantineEntryRevisionRangeRule(min=16, max=32), CappedQuarantineEntryPinnedGuardRule(limit=1000), CappedQuarantineEntryChannelLengthRule(max_length=32), CappedQuarantineEntryQuantityRangeRule(min=80, max=80), CappedQuarantineEntryPriorityRangeRule(min=80, max=3600)],
    )


class CappedQuarantineEntryStore(Protocol):
    """Keeps capped quarantine entries by code."""

    def find(self, code: str) -> CappedQuarantineEntry | None: ...

    def save(self, item: CappedQuarantineEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedQuarantineEntry]: ...


@dataclass
class MemoryCappedQuarantineEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedQuarantineEntry]
    order: list[str]

    def find(self, code: str) -> CappedQuarantineEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedQuarantineEntry) -> None:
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

    def list(self) -> list[CappedQuarantineEntry]:
        out: list[CappedQuarantineEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_quarantine_entry_store() -> CappedQuarantineEntryStore:
    return MemoryCappedQuarantineEntryStore(items={}, order=[])


@dataclass
class CachedCappedQuarantineEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedQuarantineEntryStore
    entries: dict[str, CappedQuarantineEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedQuarantineEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedQuarantineEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedQuarantineEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedQuarantineEntry]:
        return self.inner.list()


def new_cached_capped_quarantine_entry_store(
    inner: MemoryCappedQuarantineEntryStore,
    ttl: int,
    clock: Clock,
) -> CappedQuarantineEntryStore:
    return CachedCappedQuarantineEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedQuarantineEntryQuery:
    """Selects capped quarantine entries. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedQuarantineEntry) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedQuarantineEntry]) -> list[CappedQuarantineEntry]:
        matched: list[CappedQuarantineEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_quarantine_entries(
    store: CappedQuarantineEntryStore,
    query: CappedQuarantineEntryQuery,
) -> list[CappedQuarantineEntry]:
    return query.apply(store.list())


class CappedQuarantineEntryAdjuster(Protocol):
    """One step of the capped quarantine entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQuarantineEntry, value: float) -> float: ...


@dataclass
class CappedQuarantineEntryMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: CappedQuarantineEntry, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class TieredCappedQuarantineEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedQuarantineEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedQuarantineEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedQuarantineEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCappedQuarantineEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedQuarantineEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedQuarantineEntryEngine:
    """Runs the capped quarantine entry steps in order and keeps a trace of each."""

    steps: list[CappedQuarantineEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedQuarantineEntry) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[CappedQuarantineEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_quarantine_entry_engine() -> CappedQuarantineEntryEngine:
    return CappedQuarantineEntryEngine(
        steps=[CappedQuarantineEntryMarginOffsetAdjuster(weight=0.98), TieredCappedQuarantineEntryAdjuster(bounds=[2202.0, 7637.0, 9571.0], rates=[1.05, 1.19, 0.92]), MinimumCappedQuarantineEntryAdjuster(minimum=30.5), RoundingCappedQuarantineEntryAdjuster(step=5.0)],
        trace=[],
        floor=2.0,
        ceiling=56158.2,
    )


@dataclass
class CappedQuarantineEntryView:
    """How screens and exports show a capped quarantine entry."""

    code: str
    title_text: str
    revision: str
    margin: str
    quantity_text: str
    pinned: str
    channel: str
    model_id: str
    priority: str
    notes: str
    description: str
    status_label: str


def to_capped_quarantine_entry_view(item: CappedQuarantineEntry) -> CappedQuarantineEntryView:
    return CappedQuarantineEntryView(
        code=truncate(item.code, 80),
        title_text=item.title,
        revision=str(item.revision),
        margin=format(item.margin, ".2f"),
        quantity_text=str(item.quantity),
        pinned=f"{item.pinned}",
        channel=truncate(item.channel, 64),
        model_id=truncate(item.model_id, 120),
        priority=str(item.priority),
        notes=item.notes,
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_capped_quarantine_entry_views(items: list[CappedQuarantineEntry]) -> list[CappedQuarantineEntryView]:
    views: list[CappedQuarantineEntryView] = []
    for item in items:
        views.append(to_capped_quarantine_entry_view(item))
    return views


def sum_capped_quarantine_entry_view(view: CappedQuarantineEntryView) -> float:
    parsed_revision = int(view.revision)
    parsed_margin = float(view.margin)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_revision) + parsed_margin + float(parsed_quantity)


@dataclass
class CappedQuarantineEntryManager:
    """Moves capped quarantine entries through their life cycle and keeps a journal of what it did."""

    store: CappedQuarantineEntryStore
    validator: CappedQuarantineEntryValidator
    clock: Clock
    journal: list[str]
    engine: CappedQuarantineEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped quarantine entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedQuarantineEntryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped quarantine entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedQuarantineEntryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped quarantine entry {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_capped_quarantine_entry_manager(
    store: CappedQuarantineEntryStore,
    clock: Clock,
) -> CappedQuarantineEntryManager:
    return CappedQuarantineEntryManager(
        store=store,
        validator=default_capped_quarantine_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_quarantine_entry_engine(),
    )


def classify_capped_quarantine_entry(score: float) -> str:
    """Names the band a capped quarantine entry score falls in."""
    if score < 6.0:
        return "minimal"
    if score < 34.8:
        return "elevated"
    if score < 36.0:
        return "watch"
    if score < 71.0:
        return "medium"
    return "critical"


def capped_quarantine_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_rule_set_windows_for_entry(items: list[RuleSetWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_capped_quarantine_entries_from_window(items: list[RuleSetWindow]) -> list[CappedQuarantineEntry]:
    out: list[CappedQuarantineEntry] = []
    for item in items:
        derived = new_capped_quarantine_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_capped_quarantine_entry(item: CappedQuarantineEntry) -> float:
    return default_rule_set_batch_weight(1, True)
