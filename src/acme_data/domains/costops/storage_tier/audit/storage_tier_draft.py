"""Storage tier drafts: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierDraftStatus(StrEnum):
    """Where a storage tier draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StorageTierDraft:
    """One storage tier draft, with what the planners need to act on it."""

    code: str
    title: str
    source: str
    name: str
    archived: bool
    quantity: int
    status: StorageTierDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StorageTierDraftStatus) -> bool:
        match self.status:
            case StorageTierDraftStatus.PLANNED:
                return next_ == StorageTierDraftStatus.SCHEDULED
            case StorageTierDraftStatus.SCHEDULED:
                match next_:
                    case StorageTierDraftStatus.COMPLETED:
                        return True
                return False
            case StorageTierDraftStatus.IN_PROGRESS:
                match next_:
                    case StorageTierDraftStatus.COMPLETED | StorageTierDraftStatus.CANCELLED:
                        return True
                return False
            case StorageTierDraftStatus.COMPLETED:
                match next_:
                    case StorageTierDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'storage tier draft'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> StorageTierDraft:
        return StorageTierDraft(
            code=self.code,
            title=self.title,
            source=self.source,
            name=self.name,
            archived=self.archived,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_storage_tier_draft(code: str, title: str) -> StorageTierDraft:
    """Starts a storage tier draft in status planned."""
    return StorageTierDraft(
        code=code,
        title=title,
        source="",
        name="",
        archived=False,
        quantity=0,
        status=StorageTierDraftStatus.PLANNED,
    )


class StorageTierDraftRule(Protocol):
    """A rule a storage tier draft must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierDraft) -> list[str]: ...


@dataclass
class StorageTierDraftRequiredCodeRule:
    message: str

    def check(self, item: StorageTierDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierDraftRequiredNameRule:
    message: str

    def check(self, item: StorageTierDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierDraftCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierDraftValidator:
    """Runs every rule of a storage tier draft."""

    rules: list[StorageTierDraftRule]

    def validate(self, item: StorageTierDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_draft_validator() -> StorageTierDraftValidator:
    return StorageTierDraftValidator(
        rules=[StorageTierDraftRequiredCodeRule(message="storage tier draft needs this field"), StorageTierDraftRequiredNameRule(message="storage tier draft needs an entry"), StorageTierDraftCodeLengthRule(max_length=16)],
    )


class StorageTierDraftStore(Protocol):
    """Keeps storage tier drafts by code."""

    def find(self, code: str) -> StorageTierDraft | None: ...

    def save(self, item: StorageTierDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierDraft]: ...


@dataclass
class MemoryStorageTierDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierDraft]
    order: list[str]

    def find(self, code: str) -> StorageTierDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierDraft) -> None:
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

    def list(self) -> list[StorageTierDraft]:
        out: list[StorageTierDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_draft_store() -> StorageTierDraftStore:
    return MemoryStorageTierDraftStore(items={}, order=[])


@dataclass
class CachedStorageTierDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierDraftStore
    entries: dict[str, StorageTierDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierDraft]:
        return self.inner.list()


def new_cached_storage_tier_draft_store(
    inner: MemoryStorageTierDraftStore,
    ttl: int,
    clock: Clock,
) -> StorageTierDraftStore:
    return CachedStorageTierDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierDraftQuery:
    """Selects storage tier drafts. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierDraft]) -> list[StorageTierDraft]:
        matched: list[StorageTierDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_drafts(store: StorageTierDraftStore, query: StorageTierDraftQuery) -> list[StorageTierDraft]:
    return query.apply(store.list())


class StorageTierDraftAdjuster(Protocol):
    """One step of the storage tier draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierDraft, value: float) -> float: ...


@dataclass
class PercentStorageTierDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStorageTierDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStorageTierDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStorageTierDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StorageTierDraftQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: StorageTierDraft, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingStorageTierDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StorageTierDraftEngine:
    """Runs the storage tier draft steps in order and keeps a trace of each."""

    steps: list[StorageTierDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierDraft) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StorageTierDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_draft_engine() -> StorageTierDraftEngine:
    return StorageTierDraftEngine(
        steps=[PercentStorageTierDraftAdjuster(percent=-22.6), CapStorageTierDraftAdjuster(cap=29368.0), TieredStorageTierDraftAdjuster(bounds=[579.0, 6669.0], rates=[0.9, 0.86]), MinimumStorageTierDraftAdjuster(minimum=47.8), StorageTierDraftQuantityOffsetAdjuster(weight=0.72), RoundingStorageTierDraftAdjuster(step=0.05)],
        trace=[],
        floor=1.2,
        ceiling=1089.3,
    )


@dataclass
class StorageTierDraftReport:
    """Totals of storage tier drafts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_storage_tier_draft_report(
    title: str,
    items: list[StorageTierDraft],
    clock: Clock,
) -> StorageTierDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StorageTierDraftWorkflow:
    """Moves storage tier drafts through their life cycle and keeps a journal of what it did."""

    store: StorageTierDraftStore
    validator: StorageTierDraftValidator
    clock: Clock
    journal: list[str]
    engine: StorageTierDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier draft {code} not found")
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


def new_storage_tier_draft_workflow(store: StorageTierDraftStore, clock: Clock) -> StorageTierDraftWorkflow:
    return StorageTierDraftWorkflow(
        store=store,
        validator=default_storage_tier_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_storage_tier_draft_engine(),
    )


def storage_tier_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_storage_tier_draft_code(code: str) -> str:
    """Puts a storage tier draft code in its canonical STD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STD-"):
        return clean
    return f"STD-{clean.replace(' ', '-')}"
