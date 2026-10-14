"""Capped budget items: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedBudgetItemStatus(StrEnum):
    """Where a capped budget item is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedBudgetItem:
    """One capped budget item, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    name: str
    window_days: int
    category: str
    duration_minutes: int
    notes: str
    status: CappedBudgetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBudgetItemStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedBudgetItemStatus) -> bool:
        match self.status:
            case CappedBudgetItemStatus.NEW:
                return next_ == CappedBudgetItemStatus.QUEUED or next_ == CappedBudgetItemStatus.FAILED
            case CappedBudgetItemStatus.QUEUED:
                match next_:
                    case CappedBudgetItemStatus.DONE:
                        return True
                return False
            case CappedBudgetItemStatus.RUNNING:
                return next_ == CappedBudgetItemStatus.DONE or next_ == CappedBudgetItemStatus.FAILED
            case CappedBudgetItemStatus.DONE:
                return next_ == CappedBudgetItemStatus.FAILED
        return False

    def move_to(self, next_: CappedBudgetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped budget item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'capped budget item'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) + float(self.window_days), 2)

    def copy(self) -> CappedBudgetItem:
        return CappedBudgetItem(
            code=self.code,
            title=self.title,
            revision=self.revision,
            name=self.name,
            window_days=self.window_days,
            category=self.category,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_budget_item(code: str, title: str) -> CappedBudgetItem:
    """Starts a capped budget item in status new."""
    return CappedBudgetItem(
        code=code,
        title=title,
        revision=0,
        name="",
        window_days=0,
        category="",
        duration_minutes=0,
        notes="",
        status=CappedBudgetItemStatus.NEW,
    )


class CappedBudgetItemRule(Protocol):
    """A rule a capped budget item must pass. Check returns its problems, or none."""

    def check(self, item: CappedBudgetItem) -> list[str]: ...


@dataclass
class CappedBudgetItemCategoryLengthRule:
    max_length: int

    def check(self, item: CappedBudgetItem) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBudgetItemAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CappedBudgetItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class CappedBudgetItemCodePrefixRule:
    prefix: str

    def check(self, item: CappedBudgetItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedBudgetItemValidator:
    """Runs every rule of a capped budget item."""

    rules: list[CappedBudgetItemRule]

    def validate(self, item: CappedBudgetItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedBudgetItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedBudgetItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_budget_item_validator() -> CappedBudgetItemValidator:
    return CappedBudgetItemValidator(
        rules=[CappedBudgetItemCategoryLengthRule(max_length=255), CappedBudgetItemAllowedTitleRule(allowed=["lenient", "capped"]), CappedBudgetItemCodePrefixRule(prefix="ACM")],
    )


class CappedBudgetItemStore(Protocol):
    """Keeps capped budget items by code."""

    def find(self, code: str) -> CappedBudgetItem | None: ...

    def save(self, item: CappedBudgetItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedBudgetItem]: ...


@dataclass
class MemoryCappedBudgetItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedBudgetItem]
    order: list[str]

    def find(self, code: str) -> CappedBudgetItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedBudgetItem) -> None:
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

    def list(self) -> list[CappedBudgetItem]:
        out: list[CappedBudgetItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_budget_item_store() -> CappedBudgetItemStore:
    return MemoryCappedBudgetItemStore(items={}, order=[])


@dataclass
class CachedCappedBudgetItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedBudgetItemStore
    entries: dict[str, CappedBudgetItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedBudgetItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedBudgetItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedBudgetItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedBudgetItem]:
        return self.inner.list()


def new_cached_capped_budget_item_store(
    inner: MemoryCappedBudgetItemStore,
    ttl: int,
    clock: Clock,
) -> CappedBudgetItemStore:
    return CachedCappedBudgetItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedBudgetItemQuery:
    """Selects capped budget items. Empty fields match all."""

    category: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedBudgetItem) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedBudgetItem]) -> list[CappedBudgetItem]:
        matched: list[CappedBudgetItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_budget_items(store: CappedBudgetItemStore, query: CappedBudgetItemQuery) -> list[CappedBudgetItem]:
    return query.apply(store.list())


class CappedBudgetItemAdjuster(Protocol):
    """One step of the capped budget item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedBudgetItem, value: float) -> float: ...


@dataclass
class MinimumCappedBudgetItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedBudgetItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCappedBudgetItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedBudgetItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedBudgetItemDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CappedBudgetItem, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapCappedBudgetItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedBudgetItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedBudgetItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedBudgetItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedBudgetItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedBudgetItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedBudgetItemEngine:
    """Runs the capped budget item steps in order and keeps a trace of each."""

    steps: list[CappedBudgetItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedBudgetItem) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[CappedBudgetItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_budget_item_engine(flags: Registry) -> CappedBudgetItemEngine:
    return CappedBudgetItemEngine(
        steps=[MinimumCappedBudgetItemAdjuster(minimum=8.4), FlaggedCappedBudgetItemAdjuster(flags=flags, flag="capped-budget-item-adaptive", percent=-4.0), CappedBudgetItemDurationMinutesOffsetAdjuster(weight=0.04), CapCappedBudgetItemAdjuster(cap=40094.0), RoundingCappedBudgetItemAdjuster(step=0.1), TieredCappedBudgetItemAdjuster(bounds=[157.0, 680.0, 1942.0], rates=[1.05, 0.91, 0.88])],
        trace=[],
        floor=1.8,
        ceiling=17937.9,
    )


@dataclass
class CappedBudgetItemView:
    """How screens and exports show a capped budget item."""

    code: str
    title: str
    revision: str
    name_text: str
    window_days: str
    category_text: str
    duration_minutes: str
    notes_text: str
    status_label: str


def to_capped_budget_item_view(item: CappedBudgetItem) -> CappedBudgetItemView:
    return CappedBudgetItemView(
        code=item.code,
        title=truncate(item.title, 64),
        revision=str(item.revision),
        name_text=item.name,
        window_days=str(item.window_days),
        category_text=item.category,
        duration_minutes=str(item.duration_minutes),
        notes_text=truncate(item.notes, 40),
        status_label=f"{item.status}".upper(),
    )


def to_capped_budget_item_views(items: list[CappedBudgetItem]) -> list[CappedBudgetItemView]:
    views: list[CappedBudgetItemView] = []
    for item in items:
        views.append(to_capped_budget_item_view(item))
    return views


def sum_capped_budget_item_view(view: CappedBudgetItemView) -> float:
    parsed_revision = int(view.revision)
    parsed_window_days = int(view.window_days)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_revision) + float(parsed_window_days) + float(parsed_duration_minutes)


@dataclass
class CappedBudgetItemManager:
    """Moves capped budget items through their life cycle and keeps a journal of what it did."""

    store: CappedBudgetItemStore
    validator: CappedBudgetItemValidator
    clock: Clock
    journal: list[str]
    engine: CappedBudgetItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped budget item {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedBudgetItemStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped budget item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedBudgetItemStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped budget item {code} not found")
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


def new_capped_budget_item_manager(
    store: CappedBudgetItemStore,
    clock: Clock,
    flags: Registry,
) -> CappedBudgetItemManager:
    return CappedBudgetItemManager(
        store=store,
        validator=default_capped_budget_item_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_budget_item_engine(flags),
    )


def classify_capped_budget_item(score: float) -> str:
    """Names the band a capped budget item score falls in."""
    if score < 33.9:
        return "watch"
    if score < 52.1:
        return "high"
    if score < 74.0:
        return "low"
    return "minimal"


def normalize_capped_budget_item_code(code: str) -> str:
    """Puts a capped budget item code in its canonical CBI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CBI-"):
        return clean
    return f"CBI-{clean.replace(' ', '-')}"
