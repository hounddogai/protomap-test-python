"""Rollback notices: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class RollbackNoticeStatus(StrEnum):
    """Where a rollback notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackNotice:
    """The record of a rollback notice and its current status."""

    code: str
    label: str
    schema_version: int
    country: str
    sample_rate: float
    summary: str
    expires_at: int
    segment: str
    capacity: int
    status: RollbackNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackNoticeStatus) -> bool:
        match self.status:
            case RollbackNoticeStatus.PROPOSED:
                return next_ == RollbackNoticeStatus.APPROVED
            case RollbackNoticeStatus.APPROVED:
                return next_ == RollbackNoticeStatus.REJECTED or next_ == RollbackNoticeStatus.WITHDRAWN
            case RollbackNoticeStatus.REJECTED:
                match next_:
                    case RollbackNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.capacity) * self.sample_rate, 2)

    def copy(self) -> RollbackNotice:
        return RollbackNotice(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            country=self.country,
            sample_rate=self.sample_rate,
            summary=self.summary,
            expires_at=self.expires_at,
            segment=self.segment,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rollback_notice(code: str, label: str) -> RollbackNotice:
    """Starts a rollback notice in status proposed."""
    return RollbackNotice(
        code=code,
        label=label,
        schema_version=0,
        country="",
        sample_rate=0.0,
        summary="",
        expires_at=0,
        segment="",
        capacity=0,
        status=RollbackNoticeStatus.PROPOSED,
    )


class RollbackNoticeRule(Protocol):
    """A rule a rollback notice must pass. Check returns its problems, or none."""

    def check(self, item: RollbackNotice) -> list[str]: ...


@dataclass
class RollbackNoticeRequiredSummaryRule:
    message: str

    def check(self, item: RollbackNotice) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackNoticeRequiredCodeRule:
    message: str

    def check(self, item: RollbackNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackNoticeSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollbackNotice) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackNoticeRequiredCountryRule:
    message: str

    def check(self, item: RollbackNotice) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackNoticeCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollbackNotice) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackNoticeRequiredLabelRule:
    message: str

    def check(self, item: RollbackNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackNoticeValidator:
    """Runs every rule of a rollback notice."""

    rules: list[RollbackNoticeRule]

    def validate(self, item: RollbackNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_notice_validator() -> RollbackNoticeValidator:
    return RollbackNoticeValidator(
        rules=[RollbackNoticeRequiredSummaryRule(message="rollback notice needs an entry"), RollbackNoticeRequiredCodeRule(message="rollback notice needs this field"), RollbackNoticeSchemaVersionRangeRule(min=120, max=3600), RollbackNoticeRequiredCountryRule(message="rollback notice needs an entry"), RollbackNoticeCapacityRangeRule(min=16, max=3600), RollbackNoticeRequiredLabelRule(message="rollback notice needs an entry")],
    )


class RollbackNoticeStore(Protocol):
    """Keeps rollback notices by code."""

    def find(self, code: str) -> RollbackNotice | None: ...

    def save(self, item: RollbackNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackNotice]: ...


@dataclass
class MemoryRollbackNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackNotice]
    order: list[str]

    def find(self, code: str) -> RollbackNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackNotice) -> None:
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

    def list(self) -> list[RollbackNotice]:
        out: list[RollbackNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_notice_store() -> RollbackNoticeStore:
    return MemoryRollbackNoticeStore(items={}, order=[])


@dataclass
class CachedRollbackNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackNoticeStore
    entries: dict[str, RollbackNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackNotice]:
        return self.inner.list()


def new_cached_rollback_notice_store(
    inner: MemoryRollbackNoticeStore,
    ttl: int,
    clock: Clock,
) -> RollbackNoticeStore:
    return CachedRollbackNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackNoticeQuery:
    """Selects rollback notices. Empty fields match all."""

    country: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackNotice]) -> list[RollbackNotice]:
        matched: list[RollbackNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_notices(store: RollbackNoticeStore, query: RollbackNoticeQuery) -> list[RollbackNotice]:
    return query.apply(store.list())


@dataclass
class RollbackNoticeView:
    """How screens and exports show a rollback notice."""

    code: str
    label: str
    schema_version: str
    country: str
    sample_rate_text: str
    summary: str
    expires_at: str
    segment: str
    capacity: str
    status_label: str


def to_rollback_notice_view(item: RollbackNotice) -> RollbackNoticeView:
    return RollbackNoticeView(
        code=item.code,
        label=item.label,
        schema_version=str(item.schema_version),
        country=item.country,
        sample_rate_text=format(item.sample_rate, ".2f"),
        summary=truncate(item.summary, 120),
        expires_at=str(item.expires_at),
        segment=truncate(item.segment, 64),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_notice_views(items: list[RollbackNotice]) -> list[RollbackNoticeView]:
    views: list[RollbackNoticeView] = []
    for item in items:
        views.append(to_rollback_notice_view(item))
    return views


def sum_rollback_notice_view(view: RollbackNoticeView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_schema_version) + parsed_sample_rate + float(parsed_expires_at)


@dataclass
class RollbackNoticeManager:
    """Moves rollback notices through their life cycle and keeps a journal of what it did."""

    store: RollbackNoticeStore
    validator: RollbackNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_rollback_notice_manager(store: RollbackNoticeStore, clock: Clock) -> RollbackNoticeManager:
    return RollbackNoticeManager(
        store=store,
        validator=default_rollback_notice_validator(),
        clock=clock,
        journal=[],
    )


def merge_rollback_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_rollback_notice(score: float) -> str:
    """Names the band a rollback notice score falls in."""
    if score < 33.4:
        return "critical"
    if score < 60.9:
        return "minimal"
    if score < 67.2:
        return "watch"
    if score < 69.5:
        return "medium"
    return "high"


def normalize_rollback_notice_code(code: str) -> str:
    """Puts a rollback notice code in its canonical RN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RN-"):
        return clean
    return f"RN-{clean.replace(' ', '-')}"
