"""Tiered connector exceptions: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_snapshot.batched_throttle_snapshot import BatchedThrottleSnapshot
from acme_data.domains.ingestion.throttle.throttle_snapshot.capped_throttle_baseline import (
    normalize_capped_throttle_baseline_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredConnectorExceptionStatus(StrEnum):
    """Where a tiered connector exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredConnectorException:
    """A tiered connector exception. Its code is unique within a tenant."""

    code: str
    name: str
    pinned: bool
    approved: bool
    revision: int
    updated_at: int
    sequence: int
    model_id: str
    version: int
    grace_days: int
    threshold: float
    status: TieredConnectorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConnectorExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredConnectorExceptionStatus) -> bool:
        match self.status:
            case TieredConnectorExceptionStatus.CREATED:
                return next_ == TieredConnectorExceptionStatus.PUBLISHED or next_ == TieredConnectorExceptionStatus.RETIRED
            case TieredConnectorExceptionStatus.VALIDATED:
                return next_ == TieredConnectorExceptionStatus.PUBLISHED or next_ == TieredConnectorExceptionStatus.RETIRED
            case TieredConnectorExceptionStatus.PUBLISHED:
                match next_:
                    case TieredConnectorExceptionStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredConnectorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered connector exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(float(self.updated_at) + float(self.revision), 2)

    def copy(self) -> TieredConnectorException:
        return TieredConnectorException(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            approved=self.approved,
            revision=self.revision,
            updated_at=self.updated_at,
            sequence=self.sequence,
            model_id=self.model_id,
            version=self.version,
            grace_days=self.grace_days,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_connector_exception(code: str, name: str) -> TieredConnectorException:
    """Starts a tiered connector exception in status created."""
    return TieredConnectorException(
        code=code,
        name=name,
        pinned=False,
        approved=False,
        revision=0,
        updated_at=0,
        sequence=0,
        model_id="",
        version=0,
        grace_days=0,
        threshold=0.0,
        status=TieredConnectorExceptionStatus.CREATED,
    )


class TieredConnectorExceptionRule(Protocol):
    """A rule a tiered connector exception must pass. Check returns its problems, or none."""

    def check(self, item: TieredConnectorException) -> list[str]: ...


@dataclass
class TieredConnectorExceptionAllowedNameRule:
    allowed: list[str]

    def check(self, item: TieredConnectorException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class TieredConnectorExceptionUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredConnectorException) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredConnectorExceptionSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TieredConnectorException) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class TieredConnectorExceptionVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredConnectorException) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredConnectorExceptionCodeLengthRule:
    max_length: int

    def check(self, item: TieredConnectorException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorExceptionCodePrefixRule:
    prefix: str

    def check(self, item: TieredConnectorException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredConnectorExceptionValidator:
    """Runs every rule of a tiered connector exception."""

    rules: list[TieredConnectorExceptionRule]

    def validate(self, item: TieredConnectorException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredConnectorException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConnectorException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_connector_exception_validator() -> TieredConnectorExceptionValidator:
    return TieredConnectorExceptionValidator(
        rules=[TieredConnectorExceptionAllowedNameRule(allowed=["scheduled"]), TieredConnectorExceptionUpdatedAtRangeRule(min=80, max=80), TieredConnectorExceptionSequenceRangeRule(min=255, max=255), TieredConnectorExceptionVersionRangeRule(min=80, max=1000), TieredConnectorExceptionCodeLengthRule(max_length=120), TieredConnectorExceptionCodePrefixRule(prefix="ACM")],
    )


class TieredConnectorExceptionStore(Protocol):
    """Keeps tiered connector exceptions by code."""

    def find(self, code: str) -> TieredConnectorException | None: ...

    def save(self, item: TieredConnectorException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConnectorException]: ...


@dataclass
class MemoryTieredConnectorExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConnectorException]
    order: list[str]

    def find(self, code: str) -> TieredConnectorException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConnectorException) -> None:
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

    def list(self) -> list[TieredConnectorException]:
        out: list[TieredConnectorException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_connector_exception_store() -> TieredConnectorExceptionStore:
    return MemoryTieredConnectorExceptionStore(items={}, order=[])


@dataclass
class CachedTieredConnectorExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConnectorExceptionStore
    entries: dict[str, TieredConnectorException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConnectorException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConnectorException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConnectorException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConnectorException]:
        return self.inner.list()


def new_cached_tiered_connector_exception_store(
    inner: MemoryTieredConnectorExceptionStore,
    ttl: int,
    clock: Clock,
) -> TieredConnectorExceptionStore:
    return CachedTieredConnectorExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConnectorExceptionQuery:
    """Selects tiered connector exceptions. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConnectorException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConnectorException]) -> list[TieredConnectorException]:
        matched: list[TieredConnectorException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_connector_exceptions(
    store: TieredConnectorExceptionStore,
    query: TieredConnectorExceptionQuery,
) -> list[TieredConnectorException]:
    return query.apply(store.list())


@dataclass
class TieredConnectorExceptionReport:
    """Totals of tiered connector exceptions by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_tiered_connector_exception_report(
    title: str,
    items: list[TieredConnectorException],
    clock: Clock,
) -> TieredConnectorExceptionReport:
    groups: dict[str, list[TieredConnectorException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredConnectorException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return TieredConnectorExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredConnectorExceptionCoordinator:
    """Moves tiered connector exceptions through their life cycle and keeps a journal of what it did."""

    store: TieredConnectorExceptionStore
    validator: TieredConnectorExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered connector exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredConnectorExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered connector exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredConnectorExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_connector_exception_coordinator(
    store: TieredConnectorExceptionStore,
    clock: Clock,
) -> TieredConnectorExceptionCoordinator:
    return TieredConnectorExceptionCoordinator(
        store=store,
        validator=default_tiered_connector_exception_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_connector_exception(score: float) -> str:
    """Names the band a tiered connector exception score falls in."""
    if score < 79.7:
        return "low"
    if score < 86.4:
        return "watch"
    if score < 92.8:
        return "ok"
    if score < 93.5:
        return "medium"
    return "minimal"


def merge_tiered_connector_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_throttle_snapshots_for_exception(items: list[BatchedThrottleSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_tiered_connector_exceptions_from_snapshot(
    items: list[BatchedThrottleSnapshot],
) -> list[TieredConnectorException]:
    out: list[TieredConnectorException] = []
    for item in items:
        derived = new_tiered_connector_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_tiered_connector_exception(item: TieredConnectorException) -> str:
    return normalize_capped_throttle_baseline_code(item.code)
