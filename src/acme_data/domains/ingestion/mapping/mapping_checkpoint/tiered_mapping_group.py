"""Tiered mapping groups: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.run_claim.rolling_sync_run_slot import (
    normalize_rolling_sync_run_slot_code,
)
from acme_data.domains.ingestion.sync_run.run_claim.scheduled_sync_run_profile import ScheduledSyncRunProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredMappingGroupStatus(StrEnum):
    """Where a tiered mapping group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredMappingGroup:
    """One tiered mapping group, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    ends_at: int
    label: str
    created_at: int
    bytes_scanned: int
    status: TieredMappingGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMappingGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredMappingGroupStatus) -> bool:
        match self.status:
            case TieredMappingGroupStatus.OPEN:
                return next_ == TieredMappingGroupStatus.RESOLVED
            case TieredMappingGroupStatus.IN_REVIEW:
                return next_ == TieredMappingGroupStatus.ARCHIVED
            case TieredMappingGroupStatus.RESOLVED:
                return next_ == TieredMappingGroupStatus.REOPENED
            case TieredMappingGroupStatus.REOPENED:
                return next_ == TieredMappingGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredMappingGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered mapping group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.ends_at) * float(self.created_at), 2)

    def copy(self) -> TieredMappingGroup:
        return TieredMappingGroup(
            code=self.code,
            name=self.name,
            channel=self.channel,
            ends_at=self.ends_at,
            label=self.label,
            created_at=self.created_at,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_mapping_group(code: str, name: str) -> TieredMappingGroup:
    """Starts a tiered mapping group in status open."""
    return TieredMappingGroup(
        code=code,
        name=name,
        channel="",
        ends_at=0,
        label="",
        created_at=0,
        bytes_scanned=0,
        status=TieredMappingGroupStatus.OPEN,
    )


class TieredMappingGroupRule(Protocol):
    """A rule a tiered mapping group must pass. Check returns its problems, or none."""

    def check(self, item: TieredMappingGroup) -> list[str]: ...


@dataclass
class TieredMappingGroupNameLengthRule:
    max_length: int

    def check(self, item: TieredMappingGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMappingGroupCodeLengthRule:
    max_length: int

    def check(self, item: TieredMappingGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMappingGroupLabelLengthRule:
    max_length: int

    def check(self, item: TieredMappingGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMappingGroupAllowedNameRule:
    allowed: list[str]

    def check(self, item: TieredMappingGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class TieredMappingGroupCodePrefixRule:
    prefix: str

    def check(self, item: TieredMappingGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredMappingGroupValidator:
    """Runs every rule of a tiered mapping group."""

    rules: list[TieredMappingGroupRule]

    def validate(self, item: TieredMappingGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredMappingGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMappingGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_mapping_group_validator() -> TieredMappingGroupValidator:
    return TieredMappingGroupValidator(
        rules=[TieredMappingGroupNameLengthRule(max_length=1000), TieredMappingGroupCodeLengthRule(max_length=64), TieredMappingGroupLabelLengthRule(max_length=80), TieredMappingGroupAllowedNameRule(allowed=["primary", "manual", "rolling"]), TieredMappingGroupCodePrefixRule(prefix="REF")],
    )


class TieredMappingGroupStore(Protocol):
    """Keeps tiered mapping groups by code."""

    def find(self, code: str) -> TieredMappingGroup | None: ...

    def save(self, item: TieredMappingGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMappingGroup]: ...


@dataclass
class MemoryTieredMappingGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMappingGroup]
    order: list[str]

    def find(self, code: str) -> TieredMappingGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMappingGroup) -> None:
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

    def list(self) -> list[TieredMappingGroup]:
        out: list[TieredMappingGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_mapping_group_store() -> TieredMappingGroupStore:
    return MemoryTieredMappingGroupStore(items={}, order=[])


@dataclass
class CachedTieredMappingGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMappingGroupStore
    entries: dict[str, TieredMappingGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMappingGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMappingGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMappingGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMappingGroup]:
        return self.inner.list()


def new_cached_tiered_mapping_group_store(
    inner: MemoryTieredMappingGroupStore,
    ttl: int,
    clock: Clock,
) -> TieredMappingGroupStore:
    return CachedTieredMappingGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMappingGroupQuery:
    """Selects tiered mapping groups. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMappingGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMappingGroup]) -> list[TieredMappingGroup]:
        matched: list[TieredMappingGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_mapping_groups(
    store: TieredMappingGroupStore,
    query: TieredMappingGroupQuery,
) -> list[TieredMappingGroup]:
    return query.apply(store.list())


class TieredMappingGroupModifier(Protocol):
    """One step of the tiered mapping group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMappingGroup, value: float) -> float: ...


@dataclass
class ChannelTieredMappingGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: TieredMappingGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredMappingGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredMappingGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredMappingGroupBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: TieredMappingGroup, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredMappingGroupEngine:
    """Runs the tiered mapping group steps in order and keeps a trace of each."""

    steps: list[TieredMappingGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredMappingGroup) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[TieredMappingGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_mapping_group_engine() -> TieredMappingGroupEngine:
    return TieredMappingGroupEngine(
        steps=[ChannelTieredMappingGroupAdjuster(factors={"retail": 0.77, "south": 1.35, "west": 1.11}), CapTieredMappingGroupAdjuster(cap=31564.0), TieredMappingGroupBytesScannedOffsetAdjuster(weight=0.76)],
        trace=[],
        floor=1.7,
        ceiling=69466.7,
    )


@dataclass
class TieredMappingGroupReport:
    """Totals of tiered mapping groups by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_tiered_mapping_group_report(
    title: str,
    items: list[TieredMappingGroup],
    clock: Clock,
) -> TieredMappingGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredMappingGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredMappingGroupDesk:
    """Moves tiered mapping groups through their life cycle and keeps a journal of what it did."""

    store: TieredMappingGroupStore
    validator: TieredMappingGroupValidator
    clock: Clock
    journal: list[str]
    engine: TieredMappingGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered mapping group {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMappingGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered mapping group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMappingGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered mapping group {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_mapping_group_desk(store: TieredMappingGroupStore, clock: Clock) -> TieredMappingGroupDesk:
    return TieredMappingGroupDesk(
        store=store,
        validator=default_tiered_mapping_group_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_mapping_group_engine(),
    )


def merge_tiered_mapping_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_mapping_group_code(code: str) -> str:
    """Puts a tiered mapping group code in its canonical TMG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TMG-"):
        return clean
    return f"TMG-{clean.replace(' ', '-')}"


def tiered_mapping_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_sync_run_profiles_for_group(items: list[ScheduledSyncRunProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_tiered_mapping_groups_from_profile(items: list[ScheduledSyncRunProfile]) -> list[TieredMappingGroup]:
    out: list[TieredMappingGroup] = []
    for item in items:
        derived = new_tiered_mapping_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_tiered_mapping_group(item: TieredMappingGroup) -> str:
    return normalize_rolling_sync_run_slot_code(item.code)
