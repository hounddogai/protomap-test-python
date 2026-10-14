"""Access request segments: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.batched_purpose_audit.default_purpose_audit import DefaultPurposeAudit
from acme_data.domains.governance.purpose.batched_purpose_audit.regional_purpose_digest import (
    regional_purpose_digest_weight,
)
from acme_data.domains.governance.retention.retention_entry.batched_retention_entry import (
    BatchedRetentionEntry,
    normalize_batched_retention_entry_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestSegmentStatus(StrEnum):
    """Where a access request segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AccessRequestSegment:
    """The record of a access request segment and its current status."""

    code: str
    name: str
    archived: bool
    updated_at: int
    retries: int
    cost: float
    ends_at: int
    visible: bool
    limit: int
    quantity: int
    status: AccessRequestSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestSegmentStatus) -> bool:
        match self.status:
            case AccessRequestSegmentStatus.PLANNED:
                return next_ == AccessRequestSegmentStatus.SCHEDULED
            case AccessRequestSegmentStatus.SCHEDULED:
                return next_ == AccessRequestSegmentStatus.COMPLETED or next_ == AccessRequestSegmentStatus.CANCELLED
            case AccessRequestSegmentStatus.IN_PROGRESS:
                match next_:
                    case AccessRequestSegmentStatus.COMPLETED | AccessRequestSegmentStatus.CANCELLED:
                        return True
                return False
            case AccessRequestSegmentStatus.COMPLETED:
                return next_ == AccessRequestSegmentStatus.CANCELLED
        return False

    def move_to(self, next_: AccessRequestSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_value(self) -> float:
        return round(float(self.quantity) * float(self.retries), 2)

    def copy(self) -> AccessRequestSegment:
        return AccessRequestSegment(
            code=self.code,
            name=self.name,
            archived=self.archived,
            updated_at=self.updated_at,
            retries=self.retries,
            cost=self.cost,
            ends_at=self.ends_at,
            visible=self.visible,
            limit=self.limit,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_access_request_segment(code: str, name: str) -> AccessRequestSegment:
    """Starts a access request segment in status planned."""
    return AccessRequestSegment(
        code=code,
        name=name,
        archived=False,
        updated_at=0,
        retries=0,
        cost=0.0,
        ends_at=0,
        visible=False,
        limit=0,
        quantity=0,
        status=AccessRequestSegmentStatus.PLANNED,
    )


class AccessRequestSegmentRule(Protocol):
    """A rule a access request segment must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestSegment) -> list[str]: ...


@dataclass
class AccessRequestSegmentRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestSegmentArchivedGuardRule:
    limit: int

    def check(self, item: AccessRequestSegment) -> list[str]:
        if item.archived and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class AccessRequestSegmentRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestSegment) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestSegmentCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestSegmentCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestSegmentCostRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestSegment) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestSegmentValidator:
    """Runs every rule of a access request segment."""

    rules: list[AccessRequestSegmentRule]

    def validate(self, item: AccessRequestSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_segment_validator() -> AccessRequestSegmentValidator:
    return AccessRequestSegmentValidator(
        rules=[AccessRequestSegmentRequiredCodeRule(message="access request segment needs this field"), AccessRequestSegmentArchivedGuardRule(limit=120), AccessRequestSegmentRetriesRangeRule(min=16, max=16), AccessRequestSegmentCodePrefixRule(prefix="OPS"), AccessRequestSegmentCodeLengthRule(max_length=3600), AccessRequestSegmentCostRangeRule(min=3.4, max=3417.0)],
    )


class AccessRequestSegmentStore(Protocol):
    """Keeps access request segments by code."""

    def find(self, code: str) -> AccessRequestSegment | None: ...

    def save(self, item: AccessRequestSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestSegment]: ...


@dataclass
class MemoryAccessRequestSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestSegment]
    order: list[str]

    def find(self, code: str) -> AccessRequestSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestSegment) -> None:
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

    def list(self) -> list[AccessRequestSegment]:
        out: list[AccessRequestSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_segment_store() -> AccessRequestSegmentStore:
    return MemoryAccessRequestSegmentStore(items={}, order=[])


@dataclass
class CachedAccessRequestSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestSegmentStore
    entries: dict[str, AccessRequestSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestSegment]:
        return self.inner.list()


def new_cached_access_request_segment_store(
    inner: MemoryAccessRequestSegmentStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestSegmentStore:
    return CachedAccessRequestSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestSegmentQuery:
    """Selects access request segments. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestSegment]) -> list[AccessRequestSegment]:
        matched: list[AccessRequestSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_segments(
    store: AccessRequestSegmentStore,
    query: AccessRequestSegmentQuery,
) -> list[AccessRequestSegment]:
    return query.apply(store.list())


class AccessRequestSegmentFactor(Protocol):
    """One step of the access request segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestSegment, value: float) -> float: ...


@dataclass
class RoundingAccessRequestSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameAccessRequestSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AccessRequestSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAccessRequestSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAccessRequestSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAccessRequestSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAccessRequestSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestSegmentEngine:
    """Runs the access request segment steps in order and keeps a trace of each."""

    steps: list[AccessRequestSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AccessRequestSegment) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[AccessRequestSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_access_request_segment_engine(flags: Registry) -> AccessRequestSegmentEngine:
    return AccessRequestSegmentEngine(
        steps=[RoundingAccessRequestSegmentAdjuster(step=0.1), NameAccessRequestSegmentAdjuster(factors={"north": 1.19}), TieredAccessRequestSegmentAdjuster(bounds=[1929.0, 3045.0, 3752.0], rates=[0.92, 1.06, 1.09]), FlaggedAccessRequestSegmentAdjuster(flags=flags, flag="access-request-segment-global", percent=-3.1), CapAccessRequestSegmentAdjuster(cap=11425.0), PercentAccessRequestSegmentAdjuster(percent=-21.7)],
        trace=[],
        floor=0.5,
        ceiling=66401.5,
    )


@dataclass
class AccessRequestSegmentReport:
    """Totals of access request segments by name."""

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


def build_access_request_segment_report(
    title: str,
    items: list[AccessRequestSegment],
    clock: Clock,
) -> AccessRequestSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestSegmentManager:
    """Moves access request segments through their life cycle and keeps a journal of what it did."""

    store: AccessRequestSegmentStore
    validator: AccessRequestSegmentValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestSegmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestSegmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_access_request_segment_manager(
    store: AccessRequestSegmentStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestSegmentManager:
    return AccessRequestSegmentManager(
        store=store,
        validator=default_access_request_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_segment_engine(flags),
    )


def classify_access_request_segment(score: float) -> str:
    """Names the band a access request segment score falls in."""
    if score < 4.2:
        return "high"
    if score < 34.8:
        return "elevated"
    if score < 79.3:
        return "watch"
    return "medium"


def normalize_access_request_segment_code(code: str) -> str:
    """Puts a access request segment code in its canonical ARS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARS-"):
        return clean
    return f"ARS-{clean.replace(' ', '-')}"


def access_request_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_default_purpose_audits_for_segment(items: list[DefaultPurposeAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_access_request_segments_from_audit(items: list[DefaultPurposeAudit]) -> list[AccessRequestSegment]:
    out: list[AccessRequestSegment] = []
    for item in items:
        derived = new_access_request_segment(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_access_request_segment(item: AccessRequestSegment) -> float:
    return regional_purpose_digest_weight(2, True)


def summarize_batched_retention_entries_for_segment(items: list[BatchedRetentionEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_access_request_segments_from_entry(items: list[BatchedRetentionEntry]) -> list[AccessRequestSegment]:
    out: list[AccessRequestSegment] = []
    for item in items:
        derived = new_access_request_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_access_request_segment(item: AccessRequestSegment) -> str:
    return normalize_batched_retention_entry_code(item.code)
