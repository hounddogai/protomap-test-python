"""Seasonal measure thresholds: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class SeasonalMeasureThresholdStatus(StrEnum):
    """Where a seasonal measure threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalMeasureThreshold:
    """A seasonal measure threshold. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    expires_at: int
    unit: str
    approved: bool
    status: SeasonalMeasureThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMeasureThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMeasureThresholdStatus) -> bool:
        match self.status:
            case SeasonalMeasureThresholdStatus.REQUESTED:
                match next_:
                    case SeasonalMeasureThresholdStatus.REVOKED:
                        return True
                return False
            case SeasonalMeasureThresholdStatus.GRANTED:
                match next_:
                    case SeasonalMeasureThresholdStatus.REVOKED | SeasonalMeasureThresholdStatus.EXPIRED:
                        return True
                return False
            case SeasonalMeasureThresholdStatus.REVOKED:
                match next_:
                    case SeasonalMeasureThresholdStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMeasureThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal measure threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.expires_at) + float(self.batch_size), 2)

    def copy(self) -> SeasonalMeasureThreshold:
        return SeasonalMeasureThreshold(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            unit=self.unit,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_measure_threshold(code: str, name: str) -> SeasonalMeasureThreshold:
    """Starts a seasonal measure threshold in status requested."""
    return SeasonalMeasureThreshold(
        code=code,
        name=name,
        batch_size=0,
        expires_at=0,
        unit="",
        approved=False,
        status=SeasonalMeasureThresholdStatus.REQUESTED,
    )


class SeasonalMeasureThresholdRule(Protocol):
    """A rule a seasonal measure threshold must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMeasureThreshold) -> list[str]: ...


@dataclass
class SeasonalMeasureThresholdCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalMeasureThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMeasureThresholdBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMeasureThreshold) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMeasureThresholdUnitLengthRule:
    max_length: int

    def check(self, item: SeasonalMeasureThreshold) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMeasureThresholdValidator:
    """Runs every rule of a seasonal measure threshold."""

    rules: list[SeasonalMeasureThresholdRule]

    def validate(self, item: SeasonalMeasureThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalMeasureThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMeasureThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_measure_threshold_validator() -> SeasonalMeasureThresholdValidator:
    return SeasonalMeasureThresholdValidator(
        rules=[SeasonalMeasureThresholdCodeLengthRule(max_length=64), SeasonalMeasureThresholdBatchSizeRangeRule(min=64, max=3600), SeasonalMeasureThresholdUnitLengthRule(max_length=3600)],
    )


class SeasonalMeasureThresholdStore(Protocol):
    """Keeps seasonal measure thresholds by code."""

    def find(self, code: str) -> SeasonalMeasureThreshold | None: ...

    def save(self, item: SeasonalMeasureThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMeasureThreshold]: ...


@dataclass
class MemorySeasonalMeasureThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMeasureThreshold]
    order: list[str]

    def find(self, code: str) -> SeasonalMeasureThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMeasureThreshold) -> None:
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

    def list(self) -> list[SeasonalMeasureThreshold]:
        out: list[SeasonalMeasureThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_measure_threshold_store() -> SeasonalMeasureThresholdStore:
    return MemorySeasonalMeasureThresholdStore(items={}, order=[])


@dataclass
class CachedSeasonalMeasureThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMeasureThresholdStore
    entries: dict[str, SeasonalMeasureThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMeasureThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMeasureThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMeasureThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMeasureThreshold]:
        return self.inner.list()


def new_cached_seasonal_measure_threshold_store(
    inner: MemorySeasonalMeasureThresholdStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMeasureThresholdStore:
    return CachedSeasonalMeasureThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMeasureThresholdQuery:
    """Selects seasonal measure thresholds. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMeasureThreshold) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMeasureThreshold]) -> list[SeasonalMeasureThreshold]:
        matched: list[SeasonalMeasureThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_measure_thresholds(
    store: SeasonalMeasureThresholdStore,
    query: SeasonalMeasureThresholdQuery,
) -> list[SeasonalMeasureThreshold]:
    return query.apply(store.list())


@dataclass
class SeasonalMeasureThresholdView:
    """How screens and exports show a seasonal measure threshold."""

    code_text: str
    name_text: str
    batch_size: str
    expires_at_text: str
    unit: str
    approved_text: str
    status_label: str


def to_seasonal_measure_threshold_view(item: SeasonalMeasureThreshold) -> SeasonalMeasureThresholdView:
    return SeasonalMeasureThresholdView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        batch_size=str(item.batch_size),
        expires_at_text=str(item.expires_at),
        unit=item.unit,
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_measure_threshold_views(
    items: list[SeasonalMeasureThreshold],
) -> list[SeasonalMeasureThresholdView]:
    views: list[SeasonalMeasureThresholdView] = []
    for item in items:
        views.append(to_seasonal_measure_threshold_view(item))
    return views


def sum_seasonal_measure_threshold_view(view: SeasonalMeasureThresholdView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_batch_size) + float(parsed_expires_at)


@dataclass
class SeasonalMeasureThresholdService:
    """Moves seasonal measure thresholds through their life cycle and keeps a journal of what it did."""

    store: SeasonalMeasureThresholdStore
    validator: SeasonalMeasureThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalMeasureThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalMeasureThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_measure_threshold_service(
    store: SeasonalMeasureThresholdStore,
    clock: Clock,
) -> SeasonalMeasureThresholdService:
    return SeasonalMeasureThresholdService(
        store=store,
        validator=default_seasonal_measure_threshold_validator(),
        clock=clock,
        journal=[],
    )


def merge_seasonal_measure_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_measure_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_measure_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_seasonal_measure_threshold_code(code: str) -> str:
    """Puts a seasonal measure threshold code in its canonical SMT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMT-"):
        return clean
    return f"SMT-{clean.replace(' ', '-')}"
