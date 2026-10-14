"""Strict cache entry checkpoints: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictCacheEntryCheckpointStatus(StrEnum):
    """Where a strict cache entry checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictCacheEntryCheckpoint:
    """One strict cache entry checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    feature_name: str
    contact_email: str
    checksum: str
    discount: float
    status: StrictCacheEntryCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCacheEntryCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictCacheEntryCheckpointStatus) -> bool:
        match self.status:
            case StrictCacheEntryCheckpointStatus.PROPOSED:
                match next_:
                    case StrictCacheEntryCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case StrictCacheEntryCheckpointStatus.APPROVED:
                match next_:
                    case StrictCacheEntryCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case StrictCacheEntryCheckpointStatus.REJECTED:
                match next_:
                    case StrictCacheEntryCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCacheEntryCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cache entry checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict cache entry checkpoint'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) + self.discount, 2)

    def copy(self) -> StrictCacheEntryCheckpoint:
        return StrictCacheEntryCheckpoint(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            feature_name=self.feature_name,
            contact_email=self.contact_email,
            checksum=self.checksum,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_cache_entry_checkpoint(code: str, label: str) -> StrictCacheEntryCheckpoint:
    """Starts a strict cache entry checkpoint in status proposed."""
    return StrictCacheEntryCheckpoint(
        code=code,
        label=label,
        quantity=0,
        feature_name="",
        contact_email="",
        checksum="",
        discount=0.0,
        status=StrictCacheEntryCheckpointStatus.PROPOSED,
    )


class StrictCacheEntryCheckpointRule(Protocol):
    """A rule a strict cache entry checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StrictCacheEntryCheckpoint) -> list[str]: ...


@dataclass
class StrictCacheEntryCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: StrictCacheEntryCheckpoint) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class StrictCacheEntryCheckpointRequiredContactEmailRule:
    message: str

    def check(self, item: StrictCacheEntryCheckpoint) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCacheEntryCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: StrictCacheEntryCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCacheEntryCheckpointContactEmailLengthRule:
    max_length: int

    def check(self, item: StrictCacheEntryCheckpoint) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCacheEntryCheckpointDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StrictCacheEntryCheckpoint) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCacheEntryCheckpointRequiredLabelRule:
    message: str

    def check(self, item: StrictCacheEntryCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCacheEntryCheckpointValidator:
    """Runs every rule of a strict cache entry checkpoint."""

    rules: list[StrictCacheEntryCheckpointRule]

    def validate(self, item: StrictCacheEntryCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCacheEntryCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCacheEntryCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cache_entry_checkpoint_validator() -> StrictCacheEntryCheckpointValidator:
    return StrictCacheEntryCheckpointValidator(
        rules=[StrictCacheEntryCheckpointQuantityRangeRule(min=80, max=3600), StrictCacheEntryCheckpointRequiredContactEmailRule(message="strict cache entry checkpoint needs this field"), StrictCacheEntryCheckpointCodeLengthRule(max_length=3600), StrictCacheEntryCheckpointContactEmailLengthRule(max_length=255), StrictCacheEntryCheckpointDiscountRangeRule(min=2.7, max=2807.2), StrictCacheEntryCheckpointRequiredLabelRule(message="strict cache entry checkpoint needs this field")],
    )


class StrictCacheEntryCheckpointStore(Protocol):
    """Keeps strict cache entry checkpoints by code."""

    def find(self, code: str) -> StrictCacheEntryCheckpoint | None: ...

    def save(self, item: StrictCacheEntryCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCacheEntryCheckpoint]: ...


@dataclass
class MemoryStrictCacheEntryCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCacheEntryCheckpoint]
    order: list[str]

    def find(self, code: str) -> StrictCacheEntryCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCacheEntryCheckpoint) -> None:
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

    def list(self) -> list[StrictCacheEntryCheckpoint]:
        out: list[StrictCacheEntryCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cache_entry_checkpoint_store() -> StrictCacheEntryCheckpointStore:
    return MemoryStrictCacheEntryCheckpointStore(items={}, order=[])


@dataclass
class CachedStrictCacheEntryCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCacheEntryCheckpointStore
    entries: dict[str, StrictCacheEntryCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCacheEntryCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCacheEntryCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCacheEntryCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCacheEntryCheckpoint]:
        return self.inner.list()


def new_cached_strict_cache_entry_checkpoint_store(
    inner: MemoryStrictCacheEntryCheckpointStore,
    ttl: int,
    clock: Clock,
) -> StrictCacheEntryCheckpointStore:
    return CachedStrictCacheEntryCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCacheEntryCheckpointQuery:
    """Selects strict cache entry checkpoints. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCacheEntryCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCacheEntryCheckpoint]) -> list[StrictCacheEntryCheckpoint]:
        matched: list[StrictCacheEntryCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cache_entry_checkpoints(
    store: StrictCacheEntryCheckpointStore,
    query: StrictCacheEntryCheckpointQuery,
) -> list[StrictCacheEntryCheckpoint]:
    return query.apply(store.list())


@dataclass
class StrictCacheEntryCheckpointView:
    """How screens and exports show a strict cache entry checkpoint."""

    code: str
    label: str
    quantity_text: str
    feature_name_text: str
    contact_email: str
    checksum: str
    discount_text: str
    status_label: str


def to_strict_cache_entry_checkpoint_view(item: StrictCacheEntryCheckpoint) -> StrictCacheEntryCheckpointView:
    return StrictCacheEntryCheckpointView(
        code=item.code,
        label=truncate(item.label, 80),
        quantity_text=str(item.quantity),
        feature_name_text=truncate(item.feature_name, 80),
        contact_email=truncate(item.contact_email, 80),
        checksum=truncate(item.checksum, 120),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_cache_entry_checkpoint_views(
    items: list[StrictCacheEntryCheckpoint],
) -> list[StrictCacheEntryCheckpointView]:
    views: list[StrictCacheEntryCheckpointView] = []
    for item in items:
        views.append(to_strict_cache_entry_checkpoint_view(item))
    return views


def sum_strict_cache_entry_checkpoint_view(view: StrictCacheEntryCheckpointView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_discount = float(view.discount_text)
    return float(parsed_quantity) + parsed_discount


@dataclass
class StrictCacheEntryCheckpointManager:
    """Moves strict cache entry checkpoints through their life cycle and keeps a journal of what it did."""

    store: StrictCacheEntryCheckpointStore
    validator: StrictCacheEntryCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictCacheEntryCheckpointStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictCacheEntryCheckpointStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_strict_cache_entry_checkpoint_manager(
    store: StrictCacheEntryCheckpointStore,
    clock: Clock,
) -> StrictCacheEntryCheckpointManager:
    return StrictCacheEntryCheckpointManager(
        store=store,
        validator=default_strict_cache_entry_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def strict_cache_entry_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_strict_cache_entry_checkpoint(score: float) -> str:
    """Names the band a strict cache entry checkpoint score falls in."""
    if score < 28.9:
        return "ok"
    if score < 47.5:
        return "medium"
    if score < 56.7:
        return "high"
    if score < 89.4:
        return "low"
    return "minimal"


def strict_cache_entry_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_strict_cache_entry_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
