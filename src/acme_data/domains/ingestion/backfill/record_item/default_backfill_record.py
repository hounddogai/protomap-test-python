"""Default backfill records: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_tier.capped_mapping_tier import normalize_capped_mapping_tier_code
from acme_data.domains.ingestion.mapping.mapping_tier.pending_mapping_item import PendingMappingItem
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultBackfillRecordStatus(StrEnum):
    """Where a default backfill record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultBackfillRecord:
    """The record of a default backfill record and its current status."""

    code: str
    title: str
    active: bool
    limit: int
    revision: int
    starts_at: int
    threshold: float
    status: DefaultBackfillRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBackfillRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultBackfillRecordStatus) -> bool:
        match self.status:
            case DefaultBackfillRecordStatus.OPEN:
                match next_:
                    case DefaultBackfillRecordStatus.RESOLVED:
                        return True
                return False
            case DefaultBackfillRecordStatus.IN_REVIEW:
                return next_ == DefaultBackfillRecordStatus.RESOLVED
            case DefaultBackfillRecordStatus.RESOLVED:
                return next_ == DefaultBackfillRecordStatus.REOPENED or next_ == DefaultBackfillRecordStatus.ARCHIVED
            case DefaultBackfillRecordStatus.REOPENED:
                return next_ == DefaultBackfillRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultBackfillRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default backfill record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'default backfill record'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.starts_at) - float(self.limit), 2)

    def copy(self) -> DefaultBackfillRecord:
        return DefaultBackfillRecord(
            code=self.code,
            title=self.title,
            active=self.active,
            limit=self.limit,
            revision=self.revision,
            starts_at=self.starts_at,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_backfill_record(code: str, title: str) -> DefaultBackfillRecord:
    """Starts a default backfill record in status open."""
    return DefaultBackfillRecord(
        code=code,
        title=title,
        active=False,
        limit=0,
        revision=0,
        starts_at=0,
        threshold=0.0,
        status=DefaultBackfillRecordStatus.OPEN,
    )


class DefaultBackfillRecordRule(Protocol):
    """A rule a default backfill record must pass. Check returns its problems, or none."""

    def check(self, item: DefaultBackfillRecord) -> list[str]: ...


@dataclass
class DefaultBackfillRecordCodePrefixRule:
    prefix: str

    def check(self, item: DefaultBackfillRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultBackfillRecordThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DefaultBackfillRecord) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultBackfillRecordStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultBackfillRecord) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultBackfillRecordValidator:
    """Runs every rule of a default backfill record."""

    rules: list[DefaultBackfillRecordRule]

    def validate(self, item: DefaultBackfillRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultBackfillRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultBackfillRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_backfill_record_validator() -> DefaultBackfillRecordValidator:
    return DefaultBackfillRecordValidator(
        rules=[DefaultBackfillRecordCodePrefixRule(prefix="Q"), DefaultBackfillRecordThresholdRangeRule(min=7.2, max=93.4), DefaultBackfillRecordStartsAtRangeRule(min=3600, max=86400)],
    )


class DefaultBackfillRecordStore(Protocol):
    """Keeps default backfill records by code."""

    def find(self, code: str) -> DefaultBackfillRecord | None: ...

    def save(self, item: DefaultBackfillRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultBackfillRecord]: ...


@dataclass
class MemoryDefaultBackfillRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultBackfillRecord]
    order: list[str]

    def find(self, code: str) -> DefaultBackfillRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultBackfillRecord) -> None:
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

    def list(self) -> list[DefaultBackfillRecord]:
        out: list[DefaultBackfillRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_backfill_record_store() -> DefaultBackfillRecordStore:
    return MemoryDefaultBackfillRecordStore(items={}, order=[])


@dataclass
class CachedDefaultBackfillRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultBackfillRecordStore
    entries: dict[str, DefaultBackfillRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultBackfillRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultBackfillRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultBackfillRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultBackfillRecord]:
        return self.inner.list()


def new_cached_default_backfill_record_store(
    inner: MemoryDefaultBackfillRecordStore,
    ttl: int,
    clock: Clock,
) -> DefaultBackfillRecordStore:
    return CachedDefaultBackfillRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultBackfillRecordQuery:
    """Selects default backfill records. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultBackfillRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultBackfillRecord]) -> list[DefaultBackfillRecord]:
        matched: list[DefaultBackfillRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_backfill_records(
    store: DefaultBackfillRecordStore,
    query: DefaultBackfillRecordQuery,
) -> list[DefaultBackfillRecord]:
    return query.apply(store.list())


class DefaultBackfillRecordModifier(Protocol):
    """One step of the default backfill record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultBackfillRecord, value: float) -> float: ...


@dataclass
class MinimumDefaultBackfillRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultBackfillRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultBackfillRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultBackfillRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleDefaultBackfillRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultBackfillRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultBackfillRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultBackfillRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultBackfillRecordEngine:
    """Runs the default backfill record steps in order and keeps a trace of each."""

    steps: list[DefaultBackfillRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultBackfillRecord) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[DefaultBackfillRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_backfill_record_engine() -> DefaultBackfillRecordEngine:
    return DefaultBackfillRecordEngine(
        steps=[MinimumDefaultBackfillRecordAdjuster(minimum=47.5), PercentDefaultBackfillRecordAdjuster(percent=-6.5), TitleDefaultBackfillRecordAdjuster(factors={"online": 0.93, "west": 0.75, "north": 0.98}), RoundingDefaultBackfillRecordAdjuster(step=1.0)],
        trace=[],
        floor=0.9,
        ceiling=55825.5,
    )


@dataclass
class DefaultBackfillRecordReport:
    """Totals of default backfill records by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_backfill_record_report(
    title: str,
    items: list[DefaultBackfillRecord],
    clock: Clock,
) -> DefaultBackfillRecordReport:
    groups: dict[str, list[DefaultBackfillRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultBackfillRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return DefaultBackfillRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultBackfillRecordCoordinator:
    """Moves default backfill records through their life cycle and keeps a journal of what it did."""

    store: DefaultBackfillRecordStore
    validator: DefaultBackfillRecordValidator
    clock: Clock
    journal: list[str]
    engine: DefaultBackfillRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default backfill record {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultBackfillRecordStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default backfill record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultBackfillRecordStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default backfill record {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_backfill_record_coordinator(
    store: DefaultBackfillRecordStore,
    clock: Clock,
) -> DefaultBackfillRecordCoordinator:
    return DefaultBackfillRecordCoordinator(
        store=store,
        validator=default_default_backfill_record_validator(),
        clock=clock,
        journal=[],
        engine=default_default_backfill_record_engine(),
    )


def default_backfill_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_default_backfill_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-backfill-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_mapping_items_for_record(items: list[PendingMappingItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_default_backfill_records_from_item(items: list[PendingMappingItem]) -> list[DefaultBackfillRecord]:
    out: list[DefaultBackfillRecord] = []
    for item in items:
        derived = new_default_backfill_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_default_backfill_record(item: DefaultBackfillRecord) -> str:
    return normalize_capped_mapping_tier_code(item.code)
