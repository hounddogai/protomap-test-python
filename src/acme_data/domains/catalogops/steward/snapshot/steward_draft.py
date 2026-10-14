"""Steward drafts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class StewardDraftStatus(StrEnum):
    """Where a steward draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StewardDraft:
    """A steward draft as the steward team keeps it."""

    code: str
    label: str
    dataset_id: str
    ceiling: float
    capacity: int
    updated_at: int
    quantity: int
    currency: str
    threshold: float
    window_days: int
    category: str
    status: StewardDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StewardDraftStatus) -> bool:
        match self.status:
            case StewardDraftStatus.DRAFT:
                match next_:
                    case StewardDraftStatus.SUSPENDED | StewardDraftStatus.CLOSED:
                        return True
                return False
            case StewardDraftStatus.PENDING:
                match next_:
                    case StewardDraftStatus.SUSPENDED:
                        return True
                return False
            case StewardDraftStatus.ACTIVE:
                match next_:
                    case StewardDraftStatus.CLOSED:
                        return True
                return False
            case StewardDraftStatus.SUSPENDED:
                return next_ == StewardDraftStatus.CLOSED
        return False

    def move_to(self, next_: StewardDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'steward draft'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.window_days) - float(self.capacity), 2)

    def copy(self) -> StewardDraft:
        return StewardDraft(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            capacity=self.capacity,
            updated_at=self.updated_at,
            quantity=self.quantity,
            currency=self.currency,
            threshold=self.threshold,
            window_days=self.window_days,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_steward_draft(code: str, label: str) -> StewardDraft:
    """Starts a steward draft in status draft."""
    return StewardDraft(
        code=code,
        label=label,
        dataset_id="",
        ceiling=0.0,
        capacity=0,
        updated_at=0,
        quantity=0,
        currency="",
        threshold=0.0,
        window_days=0,
        category="",
        status=StewardDraftStatus.DRAFT,
    )


class StewardDraftRule(Protocol):
    """A rule a steward draft must pass. Check returns its problems, or none."""

    def check(self, item: StewardDraft) -> list[str]: ...


@dataclass
class StewardDraftCapacityRangeRule:
    min: int
    max: int

    def check(self, item: StewardDraft) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardDraftRequiredLabelRule:
    message: str

    def check(self, item: StewardDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardDraftQuantityRangeRule:
    min: int
    max: int

    def check(self, item: StewardDraft) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class StewardDraftCeilingRangeRule:
    min: float
    max: float

    def check(self, item: StewardDraft) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardDraftDatasetIdLengthRule:
    max_length: int

    def check(self, item: StewardDraft) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardDraftValidator:
    """Runs every rule of a steward draft."""

    rules: list[StewardDraftRule]

    def validate(self, item: StewardDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_draft_validator() -> StewardDraftValidator:
    return StewardDraftValidator(
        rules=[StewardDraftCapacityRangeRule(min=80, max=255), StewardDraftRequiredLabelRule(message="steward draft needs this field"), StewardDraftQuantityRangeRule(min=32, max=80), StewardDraftCeilingRangeRule(min=3.4, max=4534.8), StewardDraftDatasetIdLengthRule(max_length=1000)],
    )


class StewardDraftStore(Protocol):
    """Keeps steward drafts by code."""

    def find(self, code: str) -> StewardDraft | None: ...

    def save(self, item: StewardDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardDraft]: ...


@dataclass
class MemoryStewardDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardDraft]
    order: list[str]

    def find(self, code: str) -> StewardDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardDraft) -> None:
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

    def list(self) -> list[StewardDraft]:
        out: list[StewardDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_draft_store() -> StewardDraftStore:
    return MemoryStewardDraftStore(items={}, order=[])


@dataclass
class CachedStewardDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardDraftStore
    entries: dict[str, StewardDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardDraft]:
        return self.inner.list()


def new_cached_steward_draft_store(inner: MemoryStewardDraftStore, ttl: int, clock: Clock) -> StewardDraftStore:
    return CachedStewardDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardDraftQuery:
    """Selects steward drafts. Empty fields match all."""

    category: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardDraft) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardDraft]) -> list[StewardDraft]:
        matched: list[StewardDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_drafts(store: StewardDraftStore, query: StewardDraftQuery) -> list[StewardDraft]:
    return query.apply(store.list())


class StewardDraftFactor(Protocol):
    """One step of the steward draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardDraft, value: float) -> float: ...


@dataclass
class TieredStewardDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStewardDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStewardDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStewardDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardDraftQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: StewardDraft, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CategoryStewardDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StewardDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardDraftEngine:
    """Runs the steward draft steps in order and keeps a trace of each."""

    steps: list[StewardDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardDraft) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_draft_engine() -> StewardDraftEngine:
    return StewardDraftEngine(
        steps=[TieredStewardDraftAdjuster(bounds=[1598.0, 5347.0], rates=[1.17, 0.92]), CapStewardDraftAdjuster(cap=20444.0), MinimumStewardDraftAdjuster(minimum=22.1), PercentStewardDraftAdjuster(percent=-4.6), StewardDraftQuantityOffsetAdjuster(weight=0.05), CategoryStewardDraftAdjuster(factors={"west": 1.29, "retail": 0.74})],
        trace=[],
        floor=4.5,
        ceiling=13097.9,
    )


@dataclass
class StewardDraftView:
    """How screens and exports show a steward draft."""

    code: str
    label: str
    dataset_id_text: str
    ceiling_text: str
    capacity: str
    updated_at: str
    quantity: str
    currency: str
    threshold: str
    window_days: str
    category: str
    status_label: str


def to_steward_draft_view(item: StewardDraft) -> StewardDraftView:
    return StewardDraftView(
        code=item.code,
        label=truncate(item.label, 40),
        dataset_id_text=item.dataset_id,
        ceiling_text=format(item.ceiling, ".2f"),
        capacity=str(item.capacity),
        updated_at=str(item.updated_at),
        quantity=str(item.quantity),
        currency=truncate(item.currency, 40),
        threshold=format(item.threshold, ".2f"),
        window_days=str(item.window_days),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_steward_draft_views(items: list[StewardDraft]) -> list[StewardDraftView]:
    views: list[StewardDraftView] = []
    for item in items:
        views.append(to_steward_draft_view(item))
    return views


def sum_steward_draft_view(view: StewardDraftView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_capacity = int(view.capacity)
    parsed_updated_at = int(view.updated_at)
    return parsed_ceiling + float(parsed_capacity) + float(parsed_updated_at)


def merge_steward_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43313.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43313.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_steward_draft_code(code: str) -> str:
    """Puts a steward draft code in its canonical SD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SD-"):
        return clean
    return f"SD-{clean.replace(' ', '-')}"


def steward_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
