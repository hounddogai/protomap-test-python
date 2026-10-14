"""Default throttle adjustments: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_snapshot.batched_mapping_snapshot import (
    BatchedMappingSnapshot,
    batched_mapping_snapshot_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultThrottleAdjustmentStatus(StrEnum):
    """Where a default throttle adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultThrottleAdjustment:
    """The record of a default throttle adjustment and its current status."""

    code: str
    title: str
    rate: float
    segment: str
    external_ref: str
    margin: float
    checksum: str
    status: DefaultThrottleAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultThrottleAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultThrottleAdjustmentStatus) -> bool:
        match self.status:
            case DefaultThrottleAdjustmentStatus.IDLE:
                return next_ == DefaultThrottleAdjustmentStatus.READY
            case DefaultThrottleAdjustmentStatus.WARMING:
                return next_ == DefaultThrottleAdjustmentStatus.STOPPED
            case DefaultThrottleAdjustmentStatus.READY:
                return next_ == DefaultThrottleAdjustmentStatus.DRAINING or next_ == DefaultThrottleAdjustmentStatus.STOPPED
            case DefaultThrottleAdjustmentStatus.DRAINING:
                return next_ == DefaultThrottleAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: DefaultThrottleAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default throttle adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(self.margin * self.rate, 2)

    def copy(self) -> DefaultThrottleAdjustment:
        return DefaultThrottleAdjustment(
            code=self.code,
            title=self.title,
            rate=self.rate,
            segment=self.segment,
            external_ref=self.external_ref,
            margin=self.margin,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_throttle_adjustment(code: str, title: str) -> DefaultThrottleAdjustment:
    """Starts a default throttle adjustment in status idle."""
    return DefaultThrottleAdjustment(
        code=code,
        title=title,
        rate=0.0,
        segment="",
        external_ref="",
        margin=0.0,
        checksum="",
        status=DefaultThrottleAdjustmentStatus.IDLE,
    )


class DefaultThrottleAdjustmentRule(Protocol):
    """A rule a default throttle adjustment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultThrottleAdjustment) -> list[str]: ...


@dataclass
class DefaultThrottleAdjustmentExternalRefLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleAdjustment) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleAdjustmentSegmentLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleAdjustment) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleAdjustmentRateRangeRule:
    min: float
    max: float

    def check(self, item: DefaultThrottleAdjustment) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class DefaultThrottleAdjustmentRequiredExternalRefRule:
    message: str

    def check(self, item: DefaultThrottleAdjustment) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottleAdjustmentValidator:
    """Runs every rule of a default throttle adjustment."""

    rules: list[DefaultThrottleAdjustmentRule]

    def validate(self, item: DefaultThrottleAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultThrottleAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultThrottleAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_throttle_adjustment_validator() -> DefaultThrottleAdjustmentValidator:
    return DefaultThrottleAdjustmentValidator(
        rules=[DefaultThrottleAdjustmentExternalRefLengthRule(max_length=64), DefaultThrottleAdjustmentSegmentLengthRule(max_length=255), DefaultThrottleAdjustmentRateRangeRule(min=5.8, max=2278.8), DefaultThrottleAdjustmentRequiredExternalRefRule(message="default throttle adjustment needs an entry")],
    )


class DefaultThrottleAdjustmentStore(Protocol):
    """Keeps default throttle adjustments by code."""

    def find(self, code: str) -> DefaultThrottleAdjustment | None: ...

    def save(self, item: DefaultThrottleAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultThrottleAdjustment]: ...


@dataclass
class MemoryDefaultThrottleAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultThrottleAdjustment]
    order: list[str]

    def find(self, code: str) -> DefaultThrottleAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultThrottleAdjustment) -> None:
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

    def list(self) -> list[DefaultThrottleAdjustment]:
        out: list[DefaultThrottleAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_throttle_adjustment_store() -> DefaultThrottleAdjustmentStore:
    return MemoryDefaultThrottleAdjustmentStore(items={}, order=[])


@dataclass
class CachedDefaultThrottleAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultThrottleAdjustmentStore
    entries: dict[str, DefaultThrottleAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultThrottleAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultThrottleAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultThrottleAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultThrottleAdjustment]:
        return self.inner.list()


def new_cached_default_throttle_adjustment_store(
    inner: MemoryDefaultThrottleAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultThrottleAdjustmentStore:
    return CachedDefaultThrottleAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultThrottleAdjustmentQuery:
    """Selects default throttle adjustments. Empty fields match all."""

    segment: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultThrottleAdjustment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultThrottleAdjustment]) -> list[DefaultThrottleAdjustment]:
        matched: list[DefaultThrottleAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_throttle_adjustments(
    store: DefaultThrottleAdjustmentStore,
    query: DefaultThrottleAdjustmentQuery,
) -> list[DefaultThrottleAdjustment]:
    return query.apply(store.list())


@dataclass
class DefaultThrottleAdjustmentReport:
    """Totals of default throttle adjustments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_default_throttle_adjustment_report(
    title: str,
    items: list[DefaultThrottleAdjustment],
    clock: Clock,
) -> DefaultThrottleAdjustmentReport:
    groups: dict[str, list[DefaultThrottleAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultThrottleAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return DefaultThrottleAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultThrottleAdjustmentCoordinator:
    """Moves default throttle adjustments through their life cycle and keeps a journal of what it did."""

    store: DefaultThrottleAdjustmentStore
    validator: DefaultThrottleAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultThrottleAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultThrottleAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_default_throttle_adjustment_coordinator(
    store: DefaultThrottleAdjustmentStore,
    clock: Clock,
) -> DefaultThrottleAdjustmentCoordinator:
    return DefaultThrottleAdjustmentCoordinator(
        store=store,
        validator=default_default_throttle_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def default_throttle_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_throttle_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_default_throttle_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-throttle-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_mapping_snapshots_for_adjustment(items: list[BatchedMappingSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_default_throttle_adjustments_from_snapshot(
    items: list[BatchedMappingSnapshot],
) -> list[DefaultThrottleAdjustment]:
    out: list[DefaultThrottleAdjustment] = []
    for item in items:
        derived = new_default_throttle_adjustment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_default_throttle_adjustment(item: DefaultThrottleAdjustment) -> str:
    return batched_mapping_snapshot_bucket(item.projected_exposure())
