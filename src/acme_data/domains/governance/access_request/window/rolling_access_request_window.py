"""Rolling access request windows: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.retention_preference.batched_retention_window import (
    classify_batched_retention_window,
)
from acme_data.domains.governance.retention.retention_preference.retention_override import RetentionOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RollingAccessRequestWindowStatus(StrEnum):
    """Where a rolling access request window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingAccessRequestWindow:
    """A rolling access request window as the access request team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    batch_size: int
    visible: bool
    status: RollingAccessRequestWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestWindowStatus) -> bool:
        match self.status:
            case RollingAccessRequestWindowStatus.PLANNED:
                return next_ == RollingAccessRequestWindowStatus.CANCELLED
            case RollingAccessRequestWindowStatus.SCHEDULED:
                return next_ == RollingAccessRequestWindowStatus.CANCELLED
            case RollingAccessRequestWindowStatus.IN_PROGRESS:
                match next_:
                    case RollingAccessRequestWindowStatus.COMPLETED | RollingAccessRequestWindowStatus.CANCELLED:
                        return True
                return False
            case RollingAccessRequestWindowStatus.COMPLETED:
                match next_:
                    case RollingAccessRequestWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAccessRequestWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> RollingAccessRequestWindow:
        return RollingAccessRequestWindow(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            batch_size=self.batch_size,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_access_request_window(code: str, label: str) -> RollingAccessRequestWindow:
    """Starts a rolling access request window in status planned."""
    return RollingAccessRequestWindow(
        code=code,
        label=label,
        attributes={},
        batch_size=0,
        visible=False,
        status=RollingAccessRequestWindowStatus.PLANNED,
    )


class RollingAccessRequestWindowRule(Protocol):
    """A rule a rolling access request window must pass. Check returns its problems, or none."""

    def check(self, item: RollingAccessRequestWindow) -> list[str]: ...


@dataclass
class RollingAccessRequestWindowCodePrefixRule:
    prefix: str

    def check(self, item: RollingAccessRequestWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingAccessRequestWindowVisibleGuardRule:
    limit: int

    def check(self, item: RollingAccessRequestWindow) -> list[str]:
        if item.visible and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingAccessRequestWindowRequiredCodeRule:
    message: str

    def check(self, item: RollingAccessRequestWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAccessRequestWindowRequiredLabelRule:
    message: str

    def check(self, item: RollingAccessRequestWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAccessRequestWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RollingAccessRequestWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class RollingAccessRequestWindowValidator:
    """Runs every rule of a rolling access request window."""

    rules: list[RollingAccessRequestWindowRule]

    def validate(self, item: RollingAccessRequestWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingAccessRequestWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAccessRequestWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_access_request_window_validator() -> RollingAccessRequestWindowValidator:
    return RollingAccessRequestWindowValidator(
        rules=[RollingAccessRequestWindowCodePrefixRule(prefix="Q"), RollingAccessRequestWindowVisibleGuardRule(limit=64), RollingAccessRequestWindowRequiredCodeRule(message="rolling access request window needs this field"), RollingAccessRequestWindowRequiredLabelRule(message="rolling access request window needs this field"), RollingAccessRequestWindowAllowedLabelRule(allowed=["global", "weighted"])],
    )


class RollingAccessRequestWindowStore(Protocol):
    """Keeps rolling access request windows by code."""

    def find(self, code: str) -> RollingAccessRequestWindow | None: ...

    def save(self, item: RollingAccessRequestWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAccessRequestWindow]: ...


@dataclass
class MemoryRollingAccessRequestWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAccessRequestWindow]
    order: list[str]

    def find(self, code: str) -> RollingAccessRequestWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAccessRequestWindow) -> None:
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

    def list(self) -> list[RollingAccessRequestWindow]:
        out: list[RollingAccessRequestWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_access_request_window_store() -> RollingAccessRequestWindowStore:
    return MemoryRollingAccessRequestWindowStore(items={}, order=[])


@dataclass
class CachedRollingAccessRequestWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAccessRequestWindowStore
    entries: dict[str, RollingAccessRequestWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAccessRequestWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAccessRequestWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAccessRequestWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAccessRequestWindow]:
        return self.inner.list()


def new_cached_rolling_access_request_window_store(
    inner: MemoryRollingAccessRequestWindowStore,
    ttl: int,
    clock: Clock,
) -> RollingAccessRequestWindowStore:
    return CachedRollingAccessRequestWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAccessRequestWindowQuery:
    """Selects rolling access request windows. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAccessRequestWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAccessRequestWindow]) -> list[RollingAccessRequestWindow]:
        matched: list[RollingAccessRequestWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_access_request_windows(
    store: RollingAccessRequestWindowStore,
    query: RollingAccessRequestWindowQuery,
) -> list[RollingAccessRequestWindow]:
    return query.apply(store.list())


@dataclass
class RollingAccessRequestWindowView:
    """How screens and exports show a rolling access request window."""

    code: str
    label_text: str
    batch_size_text: str
    visible_text: str
    status_label: str


def to_rolling_access_request_window_view(item: RollingAccessRequestWindow) -> RollingAccessRequestWindowView:
    return RollingAccessRequestWindowView(
        code=item.code,
        label_text=item.label,
        batch_size_text=str(item.batch_size),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_access_request_window_views(
    items: list[RollingAccessRequestWindow],
) -> list[RollingAccessRequestWindowView]:
    views: list[RollingAccessRequestWindowView] = []
    for item in items:
        views.append(to_rolling_access_request_window_view(item))
    return views


def sum_rolling_access_request_window_view(view: RollingAccessRequestWindowView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_batch_size)


def rolling_access_request_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65195.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65195.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_access_request_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_access_request_window_code(code: str) -> str:
    """Puts a rolling access request window code in its canonical RARW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RARW-"):
        return clean
    return f"RARW-{clean.replace(' ', '-')}"


def rolling_access_request_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_retention_overrides_for_window(items: list[RetentionOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rolling_access_request_windows_from_override(
    items: list[RetentionOverride],
) -> list[RollingAccessRequestWindow]:
    out: list[RollingAccessRequestWindow] = []
    for item in items:
        derived = new_rolling_access_request_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_rolling_access_request_window(item: RollingAccessRequestWindow) -> str:
    return classify_batched_retention_window(item.measured_value())
