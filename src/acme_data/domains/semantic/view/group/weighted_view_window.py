"""Weighted view windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedViewWindowStatus(StrEnum):
    """Where a weighted view window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedViewWindow:
    """A weighted view window as the view team keeps it."""

    code: str
    label: str
    quantity: int
    category: str
    bytes_scanned: int
    status: WeightedViewWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewWindowStatus) -> bool:
        match self.status:
            case WeightedViewWindowStatus.REQUESTED:
                match next_:
                    case WeightedViewWindowStatus.GRANTED:
                        return True
                return False
            case WeightedViewWindowStatus.GRANTED:
                match next_:
                    case WeightedViewWindowStatus.REVOKED | WeightedViewWindowStatus.EXPIRED:
                        return True
                return False
            case WeightedViewWindowStatus.REVOKED:
                return next_ == WeightedViewWindowStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedViewWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_volume(self) -> float:
        return round(float(self.quantity) * float(self.bytes_scanned), 2)

    def copy(self) -> WeightedViewWindow:
        return WeightedViewWindow(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            category=self.category,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_view_window(code: str, label: str) -> WeightedViewWindow:
    """Starts a weighted view window in status requested."""
    return WeightedViewWindow(
        code=code,
        label=label,
        quantity=0,
        category="",
        bytes_scanned=0,
        status=WeightedViewWindowStatus.REQUESTED,
    )


class WeightedViewWindowRule(Protocol):
    """A rule a weighted view window must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewWindow) -> list[str]: ...


@dataclass
class WeightedViewWindowAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: WeightedViewWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is too long"]
        return []


@dataclass
class WeightedViewWindowBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: WeightedViewWindow) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewWindowRequiredLabelRule:
    message: str

    def check(self, item: WeightedViewWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedViewWindow) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class WeightedViewWindowValidator:
    """Runs every rule of a weighted view window."""

    rules: list[WeightedViewWindowRule]

    def validate(self, item: WeightedViewWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedViewWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_window_validator() -> WeightedViewWindowValidator:
    return WeightedViewWindowValidator(
        rules=[WeightedViewWindowAllowedCategoryRule(allowed=[]), WeightedViewWindowBytesScannedRangeRule(min=120, max=255), WeightedViewWindowRequiredLabelRule(message="weighted view window needs an entry"), WeightedViewWindowQuantityRangeRule(min=120, max=86400)],
    )


class WeightedViewWindowStore(Protocol):
    """Keeps weighted view windows by code."""

    def find(self, code: str) -> WeightedViewWindow | None: ...

    def save(self, item: WeightedViewWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedViewWindow]: ...


@dataclass
class MemoryWeightedViewWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedViewWindow]
    order: list[str]

    def find(self, code: str) -> WeightedViewWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedViewWindow) -> None:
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

    def list(self) -> list[WeightedViewWindow]:
        out: list[WeightedViewWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_view_window_store() -> WeightedViewWindowStore:
    return MemoryWeightedViewWindowStore(items={}, order=[])


@dataclass
class CachedWeightedViewWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedViewWindowStore
    entries: dict[str, WeightedViewWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedViewWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedViewWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedViewWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedViewWindow]:
        return self.inner.list()


def new_cached_weighted_view_window_store(
    inner: MemoryWeightedViewWindowStore,
    ttl: int,
    clock: Clock,
) -> WeightedViewWindowStore:
    return CachedWeightedViewWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedViewWindowQuery:
    """Selects weighted view windows. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedViewWindow) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedViewWindow]) -> list[WeightedViewWindow]:
        matched: list[WeightedViewWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_view_windows(
    store: WeightedViewWindowStore,
    query: WeightedViewWindowQuery,
) -> list[WeightedViewWindow]:
    return query.apply(store.list())


@dataclass
class WeightedViewWindowView:
    """How screens and exports show a weighted view window."""

    code_text: str
    label_text: str
    quantity: str
    category: str
    bytes_scanned: str
    status_label: str


def to_weighted_view_window_view(item: WeightedViewWindow) -> WeightedViewWindowView:
    return WeightedViewWindowView(
        code_text=item.code,
        label_text=item.label,
        quantity=str(item.quantity),
        category=item.category,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_view_window_views(items: list[WeightedViewWindow]) -> list[WeightedViewWindowView]:
    views: list[WeightedViewWindowView] = []
    for item in items:
        views.append(to_weighted_view_window_view(item))
    return views


def sum_weighted_view_window_view(view: WeightedViewWindowView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_quantity) + float(parsed_bytes_scanned)


@dataclass
class WeightedViewWindowManager:
    """Moves weighted view windows through their life cycle and keeps a journal of what it did."""

    store: WeightedViewWindowStore
    validator: WeightedViewWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view window {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedViewWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedViewWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_weighted_view_window_manager(store: WeightedViewWindowStore, clock: Clock) -> WeightedViewWindowManager:
    return WeightedViewWindowManager(
        store=store,
        validator=default_weighted_view_window_validator(),
        clock=clock,
        journal=[],
    )


def merge_weighted_view_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_view_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_weighted_view_window_code(code: str) -> str:
    """Puts a weighted view window code in its canonical WVW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WVW-"):
        return clean
    return f"WVW-{clean.replace(' ', '-')}"


def weighted_view_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
