"""Access request bundles: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.rollup.lenient_access_request_window import (
    LenientAccessRequestWindow,
    lenient_access_request_window_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestBundleStatus(StrEnum):
    """Where a access request bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AccessRequestBundle:
    """One access request bundle, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    unit: str
    checksum: str
    model_id: str
    pinned: bool
    capacity: int
    ceiling: float
    partition: str
    status: AccessRequestBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestBundleStatus) -> bool:
        match self.status:
            case AccessRequestBundleStatus.PLANNED:
                match next_:
                    case AccessRequestBundleStatus.SCHEDULED | AccessRequestBundleStatus.COMPLETED:
                        return True
                return False
            case AccessRequestBundleStatus.SCHEDULED:
                match next_:
                    case AccessRequestBundleStatus.IN_PROGRESS | AccessRequestBundleStatus.COMPLETED:
                        return True
                return False
            case AccessRequestBundleStatus.IN_PROGRESS:
                match next_:
                    case AccessRequestBundleStatus.COMPLETED | AccessRequestBundleStatus.CANCELLED:
                        return True
                return False
            case AccessRequestBundleStatus.COMPLETED:
                return next_ == AccessRequestBundleStatus.CANCELLED
        return False

    def move_to(self, next_: AccessRequestBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.capacity) * self.ceiling, 2)

    def copy(self) -> AccessRequestBundle:
        return AccessRequestBundle(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            unit=self.unit,
            checksum=self.checksum,
            model_id=self.model_id,
            pinned=self.pinned,
            capacity=self.capacity,
            ceiling=self.ceiling,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_access_request_bundle(code: str, title: str) -> AccessRequestBundle:
    """Starts a access request bundle in status planned."""
    return AccessRequestBundle(
        code=code,
        title=title,
        attributes={},
        unit="",
        checksum="",
        model_id="",
        pinned=False,
        capacity=0,
        ceiling=0.0,
        partition="",
        status=AccessRequestBundleStatus.PLANNED,
    )


class AccessRequestBundleRule(Protocol):
    """A rule a access request bundle must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestBundle) -> list[str]: ...


@dataclass
class AccessRequestBundlePinnedGuardRule:
    limit: int

    def check(self, item: AccessRequestBundle) -> list[str]:
        if item.pinned and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class AccessRequestBundleCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestBundleAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: AccessRequestBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is missing"]
        return []


@dataclass
class AccessRequestBundleValidator:
    """Runs every rule of a access request bundle."""

    rules: list[AccessRequestBundleRule]

    def validate(self, item: AccessRequestBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_bundle_validator() -> AccessRequestBundleValidator:
    return AccessRequestBundleValidator(
        rules=[AccessRequestBundlePinnedGuardRule(limit=1000), AccessRequestBundleCodeLengthRule(max_length=16), AccessRequestBundleAllowedModelIdRule(allowed=["capped", "capped"])],
    )


class AccessRequestBundleStore(Protocol):
    """Keeps access request bundles by code."""

    def find(self, code: str) -> AccessRequestBundle | None: ...

    def save(self, item: AccessRequestBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestBundle]: ...


@dataclass
class MemoryAccessRequestBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestBundle]
    order: list[str]

    def find(self, code: str) -> AccessRequestBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestBundle) -> None:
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

    def list(self) -> list[AccessRequestBundle]:
        out: list[AccessRequestBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_bundle_store() -> AccessRequestBundleStore:
    return MemoryAccessRequestBundleStore(items={}, order=[])


@dataclass
class CachedAccessRequestBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestBundleStore
    entries: dict[str, AccessRequestBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestBundle]:
        return self.inner.list()


def new_cached_access_request_bundle_store(
    inner: MemoryAccessRequestBundleStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestBundleStore:
    return CachedAccessRequestBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestBundleQuery:
    """Selects access request bundles. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestBundle]) -> list[AccessRequestBundle]:
        matched: list[AccessRequestBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_bundles(
    store: AccessRequestBundleStore,
    query: AccessRequestBundleQuery,
) -> list[AccessRequestBundle]:
    return query.apply(store.list())


@dataclass
class AccessRequestBundleView:
    """How screens and exports show a access request bundle."""

    code: str
    title_text: str
    unit: str
    checksum: str
    model_id: str
    pinned_text: str
    capacity: str
    ceiling: str
    partition: str
    status_label: str


def to_access_request_bundle_view(item: AccessRequestBundle) -> AccessRequestBundleView:
    return AccessRequestBundleView(
        code=item.code,
        title_text=truncate(item.title, 80),
        unit=truncate(item.unit, 40),
        checksum=truncate(item.checksum, 64),
        model_id=item.model_id,
        pinned_text=f"{item.pinned}",
        capacity=str(item.capacity),
        ceiling=format(item.ceiling, ".2f"),
        partition=truncate(item.partition, 120),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_bundle_views(items: list[AccessRequestBundle]) -> list[AccessRequestBundleView]:
    views: list[AccessRequestBundleView] = []
    for item in items:
        views.append(to_access_request_bundle_view(item))
    return views


def sum_access_request_bundle_view(view: AccessRequestBundleView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_capacity) + parsed_ceiling


@dataclass
class AccessRequestBundleReport:
    """Totals of access request bundles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_access_request_bundle_report(
    title: str,
    items: list[AccessRequestBundle],
    clock: Clock,
) -> AccessRequestBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestBundleManager:
    """Moves access request bundles through their life cycle and keeps a journal of what it did."""

    store: AccessRequestBundleStore
    validator: AccessRequestBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestBundleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestBundleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_access_request_bundle_manager(store: AccessRequestBundleStore, clock: Clock) -> AccessRequestBundleManager:
    return AccessRequestBundleManager(
        store=store,
        validator=default_access_request_bundle_validator(),
        clock=clock,
        journal=[],
    )


def merge_access_request_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def access_request_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87969.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87969.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_access_request_windows_for_bundle(
    items: list[LenientAccessRequestWindow],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_access_request_bundles_from_window(items: list[LenientAccessRequestWindow]) -> list[AccessRequestBundle]:
    out: list[AccessRequestBundle] = []
    for item in items:
        derived = new_access_request_bundle(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_access_request_bundle(item: AccessRequestBundle) -> float:
    return lenient_access_request_window_weight(6, True)
