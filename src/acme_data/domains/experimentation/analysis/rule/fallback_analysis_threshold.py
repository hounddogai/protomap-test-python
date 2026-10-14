"""Fallback analysis thresholds: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class FallbackAnalysisThresholdStatus(StrEnum):
    """Where a fallback analysis threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackAnalysisThreshold:
    """A fallback analysis threshold. Its code is unique within a tenant."""

    code: str
    name: str
    checksum: str
    archived: bool
    locale: str
    ceiling: float
    status: FallbackAnalysisThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAnalysisThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackAnalysisThresholdStatus) -> bool:
        match self.status:
            case FallbackAnalysisThresholdStatus.OPEN:
                return next_ == FallbackAnalysisThresholdStatus.REOPENED or next_ == FallbackAnalysisThresholdStatus.ARCHIVED
            case FallbackAnalysisThresholdStatus.IN_REVIEW:
                return next_ == FallbackAnalysisThresholdStatus.ARCHIVED
            case FallbackAnalysisThresholdStatus.RESOLVED:
                return next_ == FallbackAnalysisThresholdStatus.REOPENED or next_ == FallbackAnalysisThresholdStatus.ARCHIVED
            case FallbackAnalysisThresholdStatus.REOPENED:
                return next_ == FallbackAnalysisThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackAnalysisThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback analysis threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> FallbackAnalysisThreshold:
        return FallbackAnalysisThreshold(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            archived=self.archived,
            locale=self.locale,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_analysis_threshold(code: str, name: str) -> FallbackAnalysisThreshold:
    """Starts a fallback analysis threshold in status open."""
    return FallbackAnalysisThreshold(
        code=code,
        name=name,
        checksum="",
        archived=False,
        locale="",
        ceiling=0.0,
        status=FallbackAnalysisThresholdStatus.OPEN,
    )


class FallbackAnalysisThresholdRule(Protocol):
    """A rule a fallback analysis threshold must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAnalysisThreshold) -> list[str]: ...


@dataclass
class FallbackAnalysisThresholdCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAnalysisThreshold) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAnalysisThresholdLocaleLengthRule:
    max_length: int

    def check(self, item: FallbackAnalysisThreshold) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAnalysisThresholdCodePrefixRule:
    prefix: str

    def check(self, item: FallbackAnalysisThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackAnalysisThresholdRequiredNameRule:
    message: str

    def check(self, item: FallbackAnalysisThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAnalysisThresholdRequiredCodeRule:
    message: str

    def check(self, item: FallbackAnalysisThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAnalysisThresholdChecksumLengthRule:
    max_length: int

    def check(self, item: FallbackAnalysisThreshold) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAnalysisThresholdValidator:
    """Runs every rule of a fallback analysis threshold."""

    rules: list[FallbackAnalysisThresholdRule]

    def validate(self, item: FallbackAnalysisThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackAnalysisThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAnalysisThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_analysis_threshold_validator() -> FallbackAnalysisThresholdValidator:
    return FallbackAnalysisThresholdValidator(
        rules=[FallbackAnalysisThresholdCeilingRangeRule(min=0.2, max=4456.6), FallbackAnalysisThresholdLocaleLengthRule(max_length=120), FallbackAnalysisThresholdCodePrefixRule(prefix="Q"), FallbackAnalysisThresholdRequiredNameRule(message="fallback analysis threshold needs a value"), FallbackAnalysisThresholdRequiredCodeRule(message="fallback analysis threshold needs this field"), FallbackAnalysisThresholdChecksumLengthRule(max_length=255)],
    )


class FallbackAnalysisThresholdStore(Protocol):
    """Keeps fallback analysis thresholds by code."""

    def find(self, code: str) -> FallbackAnalysisThreshold | None: ...

    def save(self, item: FallbackAnalysisThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAnalysisThreshold]: ...


@dataclass
class MemoryFallbackAnalysisThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAnalysisThreshold]
    order: list[str]

    def find(self, code: str) -> FallbackAnalysisThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAnalysisThreshold) -> None:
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

    def list(self) -> list[FallbackAnalysisThreshold]:
        out: list[FallbackAnalysisThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_analysis_threshold_store() -> FallbackAnalysisThresholdStore:
    return MemoryFallbackAnalysisThresholdStore(items={}, order=[])


@dataclass
class CachedFallbackAnalysisThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAnalysisThresholdStore
    entries: dict[str, FallbackAnalysisThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAnalysisThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAnalysisThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAnalysisThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAnalysisThreshold]:
        return self.inner.list()


def new_cached_fallback_analysis_threshold_store(
    inner: MemoryFallbackAnalysisThresholdStore,
    ttl: int,
    clock: Clock,
) -> FallbackAnalysisThresholdStore:
    return CachedFallbackAnalysisThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAnalysisThresholdQuery:
    """Selects fallback analysis thresholds. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAnalysisThreshold) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAnalysisThreshold]) -> list[FallbackAnalysisThreshold]:
        matched: list[FallbackAnalysisThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_analysis_thresholds(
    store: FallbackAnalysisThresholdStore,
    query: FallbackAnalysisThresholdQuery,
) -> list[FallbackAnalysisThreshold]:
    return query.apply(store.list())


@dataclass
class FallbackAnalysisThresholdService:
    """Moves fallback analysis thresholds through their life cycle and keeps a journal of what it did."""

    store: FallbackAnalysisThresholdStore
    validator: FallbackAnalysisThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback analysis threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAnalysisThresholdStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback analysis threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAnalysisThresholdStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_fallback_analysis_threshold_service(
    store: FallbackAnalysisThresholdStore,
    clock: Clock,
) -> FallbackAnalysisThresholdService:
    return FallbackAnalysisThresholdService(
        store=store,
        validator=default_fallback_analysis_threshold_validator(),
        clock=clock,
        journal=[],
    )


def fallback_analysis_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_analysis_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14523.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14523.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_analysis_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_fallback_analysis_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
